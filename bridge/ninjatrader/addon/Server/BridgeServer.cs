using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using NinjaTrader.NinjaScript.AddOns.Bridge.MarketData;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.Server
{
	internal sealed class BridgeServer : IBridgeSessionHost
	{
		private const int MaxSessions = 32;
		private const int StopTimeoutMs = 1000;

		private readonly BridgeConfig config;
		private readonly BridgeMarketData marketData;
		private readonly object gate = new object();
		private readonly HashSet<BridgeSession> sessions = new HashSet<BridgeSession>();
		private TcpListener listener;
		private CancellationTokenSource cancel;
		private Task acceptLoop;
		private BridgeSession active;
		private bool running;

		public BridgeServer(BridgeConfig config)
		{
			this.config = config;
			marketData = new BridgeMarketData(this, config);
		}

		public string Token
		{
			get { return config.Token; }
		}

		public void Start()
		{
			BridgeGuard.Run("listener start", () =>
			{
				if (!config.Enabled || running)
					return;
				try
				{
					IPAddress address = BindAddress();
					listener = new TcpListener(address, config.Port);
					cancel = new CancellationTokenSource();
					listener.Start();
					running = true;
					marketData.Start();
					acceptLoop = Task.Run(() => AcceptLoop());
					BridgeLog.Info("listening on " + address + ":" + config.Port);
				}
				catch (Exception error)
				{
					BridgeLog.Error("cannot listen: " + error);
					Stop();
				}
			});
		}

		public void Stop()
		{
			BridgeGuard.Run("listener stop", () =>
			{
				if (!running)
					return;
				running = false;
				cancel.Cancel();
				listener.Stop();
				marketData.Stop();
				BridgeSession[] open = TakeSessions();
				List<Task> tasks = new List<Task>();
				foreach (BridgeSession session in open)
				{
					session.Close();
					tasks.Add(session.WaitForExit());
				}
				if (acceptLoop != null)
					tasks.Add(acceptLoop);
				try
				{
					Task.WaitAll(tasks.ToArray(), StopTimeoutMs);
				}
				catch (AggregateException error)
				{
					BridgeLog.Error("listener shutdown: " + error.Message);
				}
				listener = null;
				acceptLoop = null;
				cancel = null;
				BridgeLog.Info("listener stopped");
			});
		}

		public bool SendCurrent(JObject message)
		{
			BridgeSession session;
			lock (gate)
				session = active;
			return session != null && session.Send(message);
		}

		public void Authenticate(BridgeSession session)
		{
			BridgeGuard.Run("client authentication", () =>
			{
				BridgeSession previous;
				lock (gate)
				{
					previous = active;
					active = session;
				}
				BridgeLog.Info("client " + session.RemoteAddress + " authenticated");
				if (previous != null && previous != session)
				{
					marketData.UnsubscribeAll();
					previous.Close();
				}
				marketData.SendStatus(true);
			});
		}

		public void Unauthenticate(BridgeSession session)
		{
			bool wasActive;
			lock (gate)
			{
				wasActive = active == session;
				if (wasActive)
					active = null;
				sessions.Remove(session);
			}
			if (wasActive)
				marketData.UnsubscribeAll();
		}

		public void Handle(BridgeSession session, BridgeRequest request)
		{
			try
			{
				switch (request.Type)
				{
					case "history_request":
						marketData.HandleHistory(Number(request, "request_id"), Text(request, "symbol"),
							Text(request, "expiry"), Number(request, "start"), Number(request, "end"),
							message => session.Send(message));
						break;
					case "subscribe":
						marketData.HandleSubscribe(Number(request, "request_id"), Text(request, "symbol"),
							Text(request, "expiry"), message => session.Send(message));
						break;
					case "unsubscribe":
						marketData.HandleUnsubscribe(Text(request, "symbol"), Text(request, "expiry"));
						break;
					default:
						session.Send(BridgeMessages.Error(null, BridgeCodes.RequestFailed,
							"unsupported message: " + request.Type));
						break;
				}
			}
			catch (BridgeProtocolException error)
			{
				session.Send(BridgeMessages.Error(null, error.Code, error.Message));
			}
			catch (Exception error)
			{
				BridgeLog.Error("request " + request.Type + ": " + error);
				session.Send(BridgeMessages.Error(null, BridgeCodes.RequestFailed, error.Message));
			}
		}

		private BridgeSession[] TakeSessions()
		{
			lock (gate)
			{
				BridgeSession[] open = new BridgeSession[sessions.Count];
				sessions.CopyTo(open);
				sessions.Clear();
				active = null;
				return open;
			}
		}

		private IPAddress BindAddress()
		{
			IPAddress address;
			if (IPAddress.TryParse(config.Host, out address))
				return address;
			IPAddress[] resolved = Dns.GetHostAddresses(config.Host);
			foreach (IPAddress candidate in resolved)
			{
				if (candidate.AddressFamily == AddressFamily.InterNetwork ||
					candidate.AddressFamily == AddressFamily.InterNetworkV6)
					return candidate;
			}
			throw new SocketException((int)SocketError.HostNotFound);
		}

		private void AcceptLoop()
		{
			try
			{
				while (!cancel.IsCancellationRequested)
				{
					TcpClient client = listener.AcceptTcpClientAsync().ConfigureAwait(false).GetAwaiter().GetResult();
					BridgeSession session = new BridgeSession(client, config, this);
					if (!AddSession(session))
					{
						BridgeLog.Error("too many sessions; rejecting " + session.RemoteAddress);
						session.Close();
						continue;
					}
					session.Start();
				}
			}
			catch (ObjectDisposedException)
			{
				/* swallow: the listener is stopped during shutdown */
			}
			catch (OperationCanceledException)
			{
				/* swallow: the listener is stopped during shutdown */
			}
			catch (Exception error)
			{
				if (running)
					BridgeLog.Error("accept: " + error.Message);
			}
		}

		private bool AddSession(BridgeSession session)
		{
			lock (gate)
			{
				if (sessions.Count >= MaxSessions)
					return false;
				sessions.Add(session);
				return true;
			}
		}

		private static long Number(BridgeRequest request, string field)
		{
			return BridgeMessages.Number(request, field);
		}

		private static string Text(BridgeRequest request, string field)
		{
			return BridgeMessages.Text(request, field);
		}
	}
}
