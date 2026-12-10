using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.Server
{
	internal interface IBridgeSessionHost
	{
		string Token { get; }
		void Authenticate(BridgeSession session);
		void Unauthenticate(BridgeSession session);
		void Handle(BridgeSession session, BridgeRequest request);
	}

	internal sealed class BridgeSession
	{
		private const int BufferSize = 65536;
		private const int QueueCapacity = 256;
		private const int GracefulCloseMs = 2000;

		private readonly TcpClient client;
		private readonly NetworkStream stream;
		private readonly BridgeConfig config;
		private readonly IBridgeSessionHost host;
		private readonly BlockingCollection<byte[]> outbound = new BlockingCollection<byte[]>(QueueCapacity);
		private readonly CancellationTokenSource cancel = new CancellationTokenSource();
		private readonly CancellationTokenSource helloCancel = new CancellationTokenSource();
		private readonly CancellationTokenSource heartbeatCancel = new CancellationTokenSource();
		private readonly BridgeFrameDecoder decoder = new BridgeFrameDecoder();
		private Task reader;
		private Task writer;
		private Task heartbeat;
		private Task helloTimeout;
		private long lastHeartbeat;
		private int authenticated;
		private int closing;

		public BridgeSession(TcpClient client, BridgeConfig config, IBridgeSessionHost host)
		{
			this.client = client;
			stream = client.GetStream();
			this.config = config;
			this.host = host;
			Interlocked.Exchange(ref lastHeartbeat, Stopwatch.GetTimestamp());
		}

		public bool IsClosed
		{
			get { return Interlocked.CompareExchange(ref closing, 0, 0) == 2; }
		}

		public bool IsAuthenticated
		{
			get { return Interlocked.CompareExchange(ref authenticated, 0, 0) != 0; }
		}

		public string RemoteAddress
		{
			get
			{
				try
				{
					return client.Client.RemoteEndPoint == null ? "unknown" : client.Client.RemoteEndPoint.ToString();
				}
				catch (ObjectDisposedException)
				{
					return "closed";
				}
				catch (SocketException)
				{
					return "unknown";
				}
			}
		}

		public void Start()
		{
			reader = ReadLoop();
			writer = WriteLoop();
			helloTimeout = HelloTimeoutLoop();
		}

		public bool Send(JObject message)
		{
			if (IsClosed)
				return false;
			try
			{
				byte[] frame = BridgeFrames.Encode(message);
				if (!outbound.TryAdd(frame))
				{
					BridgeLog.Error("send queue full for " + RemoteAddress);
					Close();
					return false;
				}
				return true;
			}
			catch (BridgeProtocolException error)
			{
				BridgeLog.Error(error.Message);
				Close();
				return false;
			}
			catch (InvalidOperationException error)
			{
				BridgeLog.Error("send queue closed: " + error.Message);
				return false;
			}
		}

		public void Close()
		{
			FinishClose();
		}

		public Task WaitForExit()
		{
			List<Task> tasks = new List<Task>();
			if (reader != null)
				tasks.Add(reader);
			if (writer != null)
				tasks.Add(writer);
			if (heartbeat != null)
				tasks.Add(heartbeat);
			if (helloTimeout != null)
				tasks.Add(helloTimeout);
			return Task.WhenAll(tasks);
		}

		private bool CloseAfterError(JObject message)
		{
			if (Interlocked.CompareExchange(ref closing, 1, 0) != 0)
				return Send(message);
			if (!Send(message))
			{
				FinishClose();
				return false;
			}
			helloCancel.Cancel();
			heartbeatCancel.Cancel();
			outbound.CompleteAdding();
			_ = ForceCloseAfterDelay();
			return false;
		}

		private async Task ForceCloseAfterDelay()
		{
			await Task.Delay(GracefulCloseMs).ConfigureAwait(false);
			FinishClose();
		}

		private void FinishClose()
		{
			if (Interlocked.Exchange(ref closing, 2) == 2)
				return;
			helloCancel.Cancel();
			heartbeatCancel.Cancel();
			cancel.Cancel();
			try
			{
				stream.Close();
				client.Close();
			}
			catch (IOException error)
			{
				BridgeLog.Error("socket close: " + error.Message);
			}
			catch (ObjectDisposedException error)
			{
				BridgeLog.Error("socket close: " + error.Message);
			}
			outbound.CompleteAdding();
			host.Unauthenticate(this);
		}

		private async Task ReadLoop()
		{
			byte[] buffer = new byte[BufferSize];
			try
			{
				while (!cancel.IsCancellationRequested)
				{
					int count = await stream.ReadAsync(buffer, 0, buffer.Length, cancel.Token).ConfigureAwait(false);
					if (count == 0)
						break;
					foreach (byte[] payload in decoder.Feed(buffer, count))
					{
						if (!Handle(payload))
							return;
					}
				}
			}
			catch (OperationCanceledException)
			{
				/* swallow: the session is closing */
			}
			catch (BridgeProtocolException error)
			{
				CloseAfterError(BridgeMessages.Error(null, error.Code, error.Message));
			}
			catch (IOException error)
			{
				if (!IsClosed)
					BridgeLog.Error("read from " + RemoteAddress + ": " + error.Message);
			}
			catch (ObjectDisposedException)
			{
				/* swallow: a closed session is expected during shutdown */
			}
			finally
			{
				if (Interlocked.CompareExchange(ref closing, 0, 0) != 1)
					FinishClose();
			}
		}

		private bool Handle(byte[] payload)
		{
			BridgeRequest request;
			try
			{
				request = BridgeMessages.Parse(payload);
			}
			catch (BridgeProtocolException error)
			{
				return CloseAfterError(BridgeMessages.Error(null, error.Code, error.Message));
			}
			catch (Exception error)
			{
				BridgeLog.Error("frame: " + error);
				return CloseAfterError(BridgeMessages.Error(null, BridgeCodes.RequestFailed, error.Message));
			}
			if (!IsAuthenticated)
				return Authenticate(request);
			if (request.Type == "hello")
				return CloseAfterError(BridgeMessages.Error(null, BridgeCodes.RequestFailed, "already authenticated"));
			if (request.Type == "heartbeat")
				Interlocked.Exchange(ref lastHeartbeat, Stopwatch.GetTimestamp());
			else
				HandleRequest(request);
			return true;
		}

		private void HandleRequest(BridgeRequest request)
		{
			try
			{
				host.Handle(this, request);
			}
			catch (BridgeProtocolException error)
			{
				CloseAfterError(BridgeMessages.Error(null, error.Code, error.Message));
			}
			catch (Exception error)
			{
				BridgeLog.Error("request " + request.Type + ": " + error);
				Send(BridgeMessages.Error(null, BridgeCodes.RequestFailed, error.Message));
			}
		}

		private bool Authenticate(BridgeRequest request)
		{
			if (request.Type != "hello")
				return CloseAfterError(BridgeMessages.Error(null, BridgeCodes.BadToken, "hello required"));
			string token;
			try
			{
				token = BridgeMessages.Text(request, "token");
			}
			catch (BridgeProtocolException error)
			{
				return CloseAfterError(BridgeMessages.Error(null, error.Code, error.Message));
			}
			if (!string.Equals(token, host.Token, StringComparison.Ordinal))
				return CloseAfterError(BridgeMessages.Error(null, BridgeCodes.BadToken, "invalid token"));
			Interlocked.Exchange(ref authenticated, 1);
			Interlocked.Exchange(ref lastHeartbeat, Stopwatch.GetTimestamp());
			helloCancel.Cancel();
			Send(BridgeMessages.Welcome());
			host.Authenticate(this);
			heartbeat = HeartbeatLoop();
			return true;
		}

		private async Task WriteLoop()
		{
			try
			{
				foreach (byte[] frame in outbound.GetConsumingEnumerable(cancel.Token))
					await stream.WriteAsync(frame, 0, frame.Length, cancel.Token).ConfigureAwait(false);
			}
			catch (OperationCanceledException)
			{
				/* swallow: the session is closing */
			}
			catch (IOException error)
			{
				if (!IsClosed)
					BridgeLog.Error("write to " + RemoteAddress + ": " + error.Message);
			}
			catch (ObjectDisposedException)
			{
				/* swallow: a closed session is expected during shutdown */
			}
			finally
			{
				FinishClose();
			}
		}

		private async Task HelloTimeoutLoop()
		{
			try
			{
				await Task.Delay(config.HelloTimeoutMs, helloCancel.Token).ConfigureAwait(false);
				if (!IsAuthenticated && !IsClosed)
					CloseAfterError(BridgeMessages.Error(null, BridgeCodes.RequestFailed, "hello timed out"));
			}
			catch (OperationCanceledException)
			{
				/* swallow: hello arrived or the session closed */
			}
		}

		private async Task HeartbeatLoop()
		{
			long timeoutTicks = config.HeartbeatTimeoutMs * Stopwatch.Frequency / 1000;
			try
			{
				while (!heartbeatCancel.IsCancellationRequested)
				{
					await Task.Delay(config.HeartbeatIntervalMs, heartbeatCancel.Token).ConfigureAwait(false);
					long last = Interlocked.CompareExchange(ref lastHeartbeat, 0, 0);
					if (Stopwatch.GetTimestamp() - last >= timeoutTicks)
					{
						BridgeLog.Info("heartbeat timeout for " + RemoteAddress);
						FinishClose();
						return;
					}
					Send(BridgeMessages.Heartbeat());
				}
			}
			catch (OperationCanceledException)
			{
				/* swallow: the session is closing */
			}
		}
	}
}
