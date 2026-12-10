using System;
using System.Collections.Generic;
using System.Windows.Threading;
using Newtonsoft.Json.Linq;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;
using NinjaTrader.NinjaScript.AddOns.Bridge.Server;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal sealed class BridgeMarketData
	{
		private readonly object gate = new object();
		private readonly BridgeServer server;
		private readonly BridgeConfig config;
		private readonly Dictionary<string, BridgeClock> clocks = new Dictionary<string, BridgeClock>();
		private readonly Dictionary<string, string> keysByInstrument = new Dictionary<string, string>();
		private readonly Dictionary<string, BridgeContract> contractsByInstrument = new Dictionary<string, BridgeContract>();
		private readonly HashSet<string> hookedInstruments = new HashSet<string>();
		private readonly BridgeHistory history;
		private readonly BridgeLiveFeed live;
		private readonly DispatcherTimer timer;
		private bool eventsHooked;
		private bool delayed;
		private string lastStatus;

		public BridgeMarketData(BridgeServer server, BridgeConfig config)
		{
			this.server = server;
			this.config = config;
			history = new BridgeHistory(config.HistoryTimeoutMs);
			live = new BridgeLiveFeed(message => server.SendCurrent(message), Clock, ReplayGap,
				config.BarCloseToleranceMs);
			timer = BridgeDispatcher.CreateTimer(TimeSpan.FromMilliseconds(250), OnTimer);
		}

		public void Start()
		{
			if (eventsHooked)
				return;
			Connection.ConnectionStatusUpdate += OnConnectionStatus;
			Connection.DelayedDataEventHandler += OnDelayedData;
			eventsHooked = true;
			history.Start();
			timer.Start();
			SendStatus(true);
		}

		public void Stop()
		{
			BridgeGuard.Run("market data stop", () =>
			{
				history.Stop();
				timer.Stop();
				live.Stop();
				if (!eventsHooked)
					return;
				Connection.ConnectionStatusUpdate -= OnConnectionStatus;
				Connection.DelayedDataEventHandler -= OnDelayedData;
				UnhookInstruments();
				eventsHooked = false;
			});
		}

		public void HandleHistory(long requestId, string symbol, string expiry, long start, long end,
			Action<JObject> reply)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("history request", () =>
			{
				BridgeContract contract = Resolve(symbol, expiry, requestId, reply);
				if (contract == null)
					return;
				Hook(contract);
				history.Run(requestId, contract, Clock(symbol, expiry), start, end, reply);
			}));
		}

		public void HandleSubscribe(long requestId, string symbol, string expiry, Action<JObject> reply)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("subscribe request", () =>
			{
				BridgeContract contract = Resolve(symbol, expiry, requestId, reply);
				if (contract == null)
					return;
				if (contract.IsExpired)
				{
					reply(BridgeMessages.Error(requestId, BridgeCodes.ExpiredContract, "contract is expired"));
					return;
				}
				Hook(contract);
				lock (gate)
				{
					keysByInstrument[contract.Instrument.FullName] = Key(symbol, expiry);
					contractsByInstrument[contract.Instrument.FullName] = contract;
				}
				SendStatus(true);
				live.Subscribe(requestId, contract, reply);
			}));
		}

		public void HandleUnsubscribe(string symbol, string expiry)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("unsubscribe request", () =>
			{
				BridgeContract contract;
				if (BridgeContract.Resolve(symbol, expiry, config, out contract) != null || contract == null)
					return;
				live.Unsubscribe(contract.Instrument.FullName);
				lock (gate)
				{
					keysByInstrument.Remove(contract.Instrument.FullName);
					contractsByInstrument.Remove(contract.Instrument.FullName);
				}
			}));
		}

		public void UnsubscribeAll()
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("unsubscribe all", () =>
			{
				live.Stop();
				lock (gate)
				{
					keysByInstrument.Clear();
					contractsByInstrument.Clear();
				}
			}));
		}

		public void SendStatus(bool force = false)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("feed status", () =>
			{
				long? lastTick = LastTick();
				bool connected = AnyDataConnected();
				string key = connected + "|" + delayed + "|" + lastTick;
				if (!force && key == lastStatus)
					return;
				lastStatus = key;
				server.SendCurrent(BridgeMessages.FeedStatus(BridgeFeedGuard.ConnectionName(), connected,
					connected && delayed, lastTick));
			}));
		}

		private void OnConnectionStatus(object sender, ConnectionStatusEventArgs args)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("connection status", () =>
			{
				if (args.PriceStatus == ConnectionStatus.Disconnected || args.Status == ConnectionStatus.Disconnected)
					delayed = false;
				live.OnConnectionStatus(sender, args);
				SendStatus();
			}));
		}

		private void OnDelayedData(object sender, DelayedDataArgs args)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("delayed data", () =>
			{
				if (args.IsReset)
					delayed = true;
				if (args.IsCleared)
					delayed = false;
				SendStatus();
			}));
		}

		private void OnTimer(object sender, EventArgs e)
		{
			BridgeGuard.Run("bar close timer", live.CheckBars);
		}

		private void OnMarketData(object sender, MarketDataEventArgs args)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("market data callback", () =>
			{
				if (args.Instrument == null || args.MarketDataType != MarketDataType.Last ||
					!BridgeBar.IsUsablePrice(args.Last))
					return;
				live.OnMarketData(sender, args);
			}));
		}

		private void ReplayGap(string symbol, string expiry, long start, long end, Action completed)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("gap history", () =>
			{
				BridgeContract contract;
				if (BridgeContract.Resolve(symbol, expiry, config, out contract) != null || contract == null)
				{
					completed();
					return;
				}
				Hook(contract);
				history.Run(0, contract, Clock(symbol, expiry), start, end, message => ReplayMessage(message, completed));
			}));
		}

		private void ReplayMessage(JObject message, Action completed)
		{
			string type = (string)message["type"];
			if (type == "history_chunk")
			{
				foreach (JToken token in (JArray)message["bars"])
					server.SendCurrent(BridgeMessages.Bar((JObject)token, 0));
			}
			else if (type == "history_end" || type == "error")
				completed();
		}

		private BridgeContract Resolve(string symbol, string expiry, long requestId, Action<JObject> reply)
		{
			BridgeContract contract;
			string error = BridgeContract.Resolve(symbol, expiry, config, out contract);
			if (error != null)
			{
				reply(BridgeMessages.Error(requestId, error, "contract is unknown, expired or unavailable"));
				return null;
			}
			string simulated;
			if (BridgeFeedGuard.IsSimulated(out simulated))
			{
				reply(BridgeMessages.Error(requestId, BridgeCodes.SimulatedFeed, simulated));
				return null;
			}
			return contract;
		}

		private void Hook(BridgeContract contract)
		{
			lock (gate)
			{
				if (!hookedInstruments.Add(contract.Instrument.FullName))
					return;
			}
			contract.Instrument.MarketDataUpdate += OnMarketData;
		}

		private void UnhookInstruments()
		{
			string[] names;
			lock (gate)
			{
				names = new string[hookedInstruments.Count];
				hookedInstruments.CopyTo(names);
				hookedInstruments.Clear();
			}
			foreach (string name in names)
			{
				Instrument instrument = Instrument.GetInstrument(name, false);
				if (instrument == null)
					continue;
				// NinjaTrader ties the handler to the thread that added it.
				BridgeDispatcher.Post(() => instrument.MarketDataUpdate -= OnMarketData);
			}
		}

		private BridgeClock Clock(string symbol, string expiry)
		{
			string key = Key(symbol, expiry);
			lock (gate)
			{
				BridgeClock clock;
				if (!clocks.TryGetValue(key, out clock))
				{
					clock = new BridgeClock();
					clocks.Add(key, clock);
				}
				return clock;
			}
		}

		private long? LastTick()
		{
			BridgeClock[] values;
			lock (gate)
			{
				values = new BridgeClock[clocks.Count];
				clocks.Values.CopyTo(values, 0);
			}
			long? last = null;
			foreach (BridgeClock clock in values)
			{
				if (!clock.HasTick || (last.HasValue && clock.LastTickNs <= last.Value))
					continue;
				last = clock.LastTickNs;
			}
			return last;
		}

		private bool AnyDataConnected()
		{
			BridgeContract[] values;
			lock (gate)
			{
				values = new BridgeContract[contractsByInstrument.Count];
				contractsByInstrument.Values.CopyTo(values, 0);
			}
			return values.Length == 0 ? BridgeFeedGuard.AnyDataConnected() :
				Array.Exists(values, contract => BridgeFeedGuard.IsDataConnected(contract.Instrument));
		}

		private static string Key(string symbol, string expiry)
		{
			return symbol + "|" + expiry;
		}
	}
}
