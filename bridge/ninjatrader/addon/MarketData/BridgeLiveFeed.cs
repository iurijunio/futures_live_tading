using System;
using System.Collections.Generic;
using Newtonsoft.Json.Linq;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal delegate void BridgeGapFetcher(string symbol, string expiry, long start, long end, Action completed);

	internal sealed class BridgeLiveFeed
	{
		private readonly object gate = new object();
		private readonly Dictionary<string, LiveState> states = new Dictionary<string, LiveState>();
		private readonly Action<JObject> broadcast;
		private readonly Func<string, string, BridgeClock> clockLookup;
		private readonly BridgeGapFetcher fetchGap;
		private readonly int closeToleranceMs;

		public BridgeLiveFeed(Action<JObject> broadcast, Func<string, string, BridgeClock> clockLookup,
			BridgeGapFetcher fetchGap, int closeToleranceMs)
		{
			this.broadcast = broadcast;
			this.clockLookup = clockLookup;
			this.fetchGap = fetchGap;
			this.closeToleranceMs = closeToleranceMs;
		}

		public void Subscribe(long requestId, BridgeContract contract, Action<JObject> reply)
		{
			BridgeGuard.Run("subscribe", () =>
			{
				Unsubscribe(contract.Instrument.FullName);
				LiveState state = new LiveState(contract,
					clockLookup(contract.Instrument.MasterInstrument.Name, contract.Expiry));
				lock (gate)
					states.Add(contract.Instrument.FullName, state);
				StartRequest(state, requestId, reply);
			});
		}

		public void Unsubscribe(string instrumentName)
		{
			BridgeGuard.Run("unsubscribe", () =>
			{
				LiveState state;
				lock (gate)
				{
					if (!states.TryGetValue(instrumentName, out state))
						return;
					states.Remove(instrumentName);
				}
				Unhook(state);
			});
		}

		public void Stop()
		{
			LiveState[] open;
			lock (gate)
			{
				open = new LiveState[states.Count];
				states.Values.CopyTo(open, 0);
				states.Clear();
			}
			foreach (LiveState state in open)
				Unhook(state);
		}

		public void CheckBars()
		{
			LiveState[] open;
			lock (gate)
			{
				open = new LiveState[states.Count];
				states.Values.CopyTo(open, 0);
			}
			foreach (LiveState state in open)
				CloseCurrent(state, closeToleranceMs);
		}

		public void OnMarketData(object sender, MarketDataEventArgs args)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("market data callback", () => OnMarketDataCore(args)));
		}

		public void OnConnectionStatus(object sender, ConnectionStatusEventArgs args)
		{
			BridgeDispatcher.Post(() => BridgeGuard.Run("connection callback", () => OnConnectionCore(args)));
		}

		private void StartRequest(LiveState state, long requestId, Action<JObject> reply)
		{
			BarsRequest request = null;
			try
			{
				request = CreateRequest(state.Contract);
				state.Request = request;
				request.Update += OnBarsUpdate;
				request.Request((sent, code, detail) => OnRequest(state, requestId, code, detail, reply));
			}
			catch (Exception error)
			{
				Unhook(state);
				BridgeLog.Error("subscribe " + requestId + ": " + error);
				reply(BridgeMessages.Error(requestId, BridgeCodes.RequestFailed, error.Message));
			}
		}

		private void OnRequest(LiveState state, long requestId, ErrorCode code, string detail, Action<JObject> reply)
		{
			BridgeGuard.Run("subscribe callback", () =>
			{
				if (code != ErrorCode.NoError)
				{
					FailSubscription(state, requestId, BridgeCodes.RequestFailed, Detail(detail, code), reply);
					return;
				}
				string simulated;
				if (BridgeFeedGuard.IsSimulated(out simulated))
				{
					FailSubscription(state, requestId, BridgeCodes.SimulatedFeed, simulated, reply);
					return;
				}
				if (!BridgeFeedGuard.IsDataConnected(state.Contract.Instrument))
				{
					FailSubscription(state, requestId, BridgeCodes.DataDisconnected, "price feed is not connected", reply);
					return;
				}
				reply(BridgeMessages.Subscribed(requestId, state.Contract.Instrument.MasterInstrument.Name,
					state.Contract.Expiry));
			});
		}

		private void FailSubscription(LiveState state, long requestId, string code, string detail, Action<JObject> reply)
		{
			Unsubscribe(state.Contract.Instrument.FullName);
			reply(BridgeMessages.Error(requestId, code, detail));
		}

		private void OnMarketDataCore(MarketDataEventArgs args)
		{
			if (args == null || args.Instrument == null || args.MarketDataType != MarketDataType.Last ||
				!BridgeBar.IsUsablePrice(args.Last))
				return;
			LiveState state;
			lock (gate)
			{
				if (!states.TryGetValue(args.Instrument.FullName, out state))
					return;
			}
			state.Clock.NoteTick(args.Time);
			long barTs = BridgeTime.TickBarOpenNs(args.Time);
			lock (gate)
			{
				if (state.LastSentNs == 0 || barTs > state.LastSentNs || barTs == state.LastLateNs)
					return;
				state.LastLateNs = barTs;
			}
			broadcast(BridgeMessages.LateTick(state.Contract.Instrument.MasterInstrument.Name,
				state.Contract.Expiry, barTs));
		}

		private void OnConnectionCore(ConnectionStatusEventArgs args)
		{
			if (args == null)
				return;
			bool lost = args.Status == ConnectionStatus.Disconnected ||
				args.Status == ConnectionStatus.ConnectionLost ||
				args.PriceStatus == ConnectionStatus.Disconnected ||
				args.PriceStatus == ConnectionStatus.ConnectionLost;
			if (!lost)
				return;
			lock (gate)
			{
				foreach (LiveState state in states.Values)
				{
					state.Stale = true;
					state.Eligible = false;
				}
			}
		}

		private void OnBarsUpdate(object sender, BarsUpdateEventArgs args)
		{
			BarsSeries series = args == null ? null : args.BarsSeries;
			if (series == null || series.Instrument == null || series.Count == 0)
				return;
			BridgeDispatcher.Post(() => BridgeGuard.Run("bars update", () => OnBarsUpdateCore(series, args.MaxIndex)));
		}

		private void OnBarsUpdateCore(BarsSeries series, int maxIndex)
		{
			LiveState state;
			lock (gate)
			{
				if (!states.TryGetValue(series.Instrument.FullName, out state))
					return;
			}
			int last = Math.Min(maxIndex, series.Count - 1);
			if (last < 0)
				return;
			long ts = BridgeTime.BarOpenNs(series.GetTime(last));
			long gapStart = 0;
			lock (gate)
			{
				state.Series = series;
				if (state.InitialBarNs == 0)
				{
					state.InitialBarNs = ts;
					state.LastBarNs = ts;
					return;
				}
				if (ts <= state.LastBarNs)
					return;
				bool contiguous = ts == state.LastBarNs + OneMinuteNs;
				if (state.Eligible && !state.Stale)
					CloseBar(state, series, state.LastBarNs);
				if (!contiguous || state.Stale)
					gapStart = GapStart(state);
				else if (!state.Eligible && state.LastSentNs < state.LastBarNs)
					gapStart = GapStart(state);
				BridgeLog.Info("new bar " + series.Instrument.FullName + " closes " +
					series.GetTime(last).ToString("s") + (contiguous ? "" : " (not contiguous)"));
				state.Eligible = contiguous && !state.Stale && !state.Recovering;
				state.Stale = false;
				state.LastBarNs = ts;
				if (gapStart > ts - OneMinuteNs)
					gapStart = 0;
			}
			if (gapStart != 0)
				StartGap(state, gapStart, ts);
		}

		private void CloseCurrent(LiveState state, int toleranceMs)
		{
			BarsSeries series;
			long barTs;
			lock (gate)
			{
				if (!state.Eligible || state.LastBarNs <= state.LastSentNs || !state.Clock.IsClosed(state.LastBarNs, toleranceMs))
					return;
				series = state.Series;
				barTs = state.LastBarNs;
			}
			CloseBar(state, series, barTs);
		}

		private void CloseBar(LiveState state, BarsSeries series, long barTs)
		{
			if (series == null || barTs <= state.LastSentNs)
				return;
			int index = FindIndex(series, barTs);
			if (index < 0)
			{
				BridgeLog.Error("live bar " + barTs + " disappeared from the bar series");
				return;
			}
			JObject bar = BridgeBar.FromSeries(series, index, state.Contract.Instrument,
				state.Contract.Expiry, "live");
			if (bar == null)
			{
				lock (gate)
					state.LastSentNs = barTs;
				return;
			}
			bool recovering;
			lock (gate)
			{
				recovering = state.Recovering;
				if (recovering)
					state.Buffered.Add(new BufferedBar(bar, barTs));
			}
			if (!recovering)
				Deliver(state, bar, barTs);
		}

		private void Deliver(LiveState state, JObject bar, long barTs)
		{
			lock (gate)
			{
				if (barTs <= state.LastSentNs)
					return;
				state.LastSentNs = barTs;
			}
			broadcast(BridgeMessages.Bar(bar, state.Clock.CloseDelayMs(barTs)));
		}

		private void StartGap(LiveState state, long start, long end)
		{
			lock (gate)
			{
				state.Recovering = true;
			}
			fetchGap(state.Contract.Instrument.MasterInstrument.Name, state.Contract.Expiry, start, end,
				() => FinishGap(state, end));
		}

		private void FinishGap(LiveState state, long end)
		{
			List<BufferedBar> buffered;
			lock (gate)
			{
				state.Recovering = false;
				state.LastSentNs = Math.Max(state.LastSentNs, end - 1);
				buffered = new List<BufferedBar>(state.Buffered);
				state.Buffered.Clear();
			}
			foreach (BufferedBar item in buffered)
				Deliver(state, item.Bar, item.Ts);
		}

		private static long GapStart(LiveState state)
		{
			long next = state.LastSentNs == 0 ? state.LastBarNs : state.LastSentNs + 1;
			// The bar already open at subscribe time is never sent: it was not observed from its
			// start, and on a delayed feed the ticks are added again on top of the loaded history.
			return Math.Max(next, state.InitialBarNs + 1);
		}

		private static BarsRequest CreateRequest(BridgeContract contract)
		{
			return new BarsRequest(contract.Instrument, 100)
			{
				BarsPeriod = new BarsPeriod
				{
					BarsPeriodType = BarsPeriodType.Minute,
					Value = 1,
					MarketDataType = MarketDataType.Last
				},
				TradingHours = contract.Hours,
				MergePolicy = MergePolicy.DoNotMerge,
				LookupPolicy = LookupPolicies.Provider,
				IsResetOnNewTradingDay = false
			};
		}

		private static int FindIndex(BarsSeries series, long barTs)
		{
			for (int index = series.Count - 1; index >= 0; index--)
			{
				if (BridgeTime.BarOpenNs(series.GetTime(index)) == barTs)
					return index;
			}
			return -1;
		}

		private void Unhook(LiveState state)
		{
			if (state.Request == null)
				return;
			state.Request.Update -= OnBarsUpdate;
			BridgeGuard.Run("bars request dispose", () => state.Request.Dispose());
			state.Request = null;
		}

		private static string Detail(string detail, ErrorCode code)
		{
			return string.IsNullOrEmpty(detail) ? "bars request failed: " + code : detail;
		}

		private const long OneMinuteNs = 60L * TimeSpan.TicksPerSecond * 100;

		private sealed class BufferedBar
		{
			public BufferedBar(JObject bar, long ts)
			{
				Bar = bar;
				Ts = ts;
			}

			public JObject Bar { get; private set; }
			public long Ts { get; private set; }
		}

		private sealed class LiveState
		{
			public LiveState(BridgeContract contract, BridgeClock clock)
			{
				Contract = contract;
				Clock = clock;
			}

			public BridgeContract Contract { get; private set; }
			public BridgeClock Clock { get; private set; }
			public BarsRequest Request { get; set; }
			public BarsSeries Series { get; set; }
			public long InitialBarNs { get; set; }
			public long LastBarNs { get; set; }
			public long LastSentNs { get; set; }
			public long LastLateNs { get; set; }
			public bool Eligible { get; set; }
			public bool Stale { get; set; }
			public bool Recovering { get; set; }
			public List<BufferedBar> Buffered { get; } = new List<BufferedBar>();
		}
	}
}
