using System;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using Newtonsoft.Json.Linq;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal sealed class BridgeHistory
	{
		private const int DaysBefore = 7;
		private const int DaysAfter = 5;

		private readonly object gate = new object();
		private readonly int timeoutMs;
		private CancellationTokenSource cancel;

		public BridgeHistory(int timeoutMs)
		{
			this.timeoutMs = timeoutMs;
			cancel = new CancellationTokenSource();
		}

		public void Start()
		{
			lock (gate)
			{
				if (cancel.IsCancellationRequested)
					cancel = new CancellationTokenSource();
			}
		}

		public void Run(long requestId, BridgeContract contract, BridgeClock clock, long start, long end,
			Action<JObject> reply)
		{
			CancellationToken token;
			lock (gate)
				token = cancel.Token;
			_ = Execute(requestId, contract, clock, start, end, reply, token);
		}

		public void Stop()
		{
			lock (gate)
				cancel.Cancel();
		}

		private async Task Execute(long requestId, BridgeContract contract, BridgeClock clock, long start, long end,
			Action<JObject> reply, CancellationToken token)
		{
			BarsRequest request = null;
			try
			{
				if (!CanServe(contract, requestId, reply))
					return;
				request = CreateRequest(contract, start, end);
				HistoryResult result = await Request(request, token).ConfigureAwait(false);
				LogResult(contract, request, result.Bars);
				if (!Accept(result, contract, requestId, reply))
					return;
				SendBars(requestId, contract, clock, start, end, result.Bars, reply);
			}
			catch (OperationCanceledException)
			{
				/* swallow: the AddOn is stopping and the client will reconnect */
			}
			catch (Exception error)
			{
				BridgeLog.Error("history " + requestId + ": " + error);
				reply(BridgeMessages.Error(requestId, BridgeCodes.RequestFailed, error.Message));
			}
			finally
			{
				if (request != null)
					BridgeGuard.Run("history dispose", () => request.Dispose());
			}
		}

		private static void LogResult(BridgeContract contract, BarsRequest request, Bars bars)
		{
			string span = bars == null || bars.Count == 0 ? "no bars" :
				bars.Count + " bars closing " + bars.GetTime(0).ToString("s") + " to " +
				bars.GetTime(bars.Count - 1).ToString("s");
			BridgeLog.Info("history " + contract.Instrument.FullName + " dates " +
				request.FromLocal.ToString("s") + " to " + request.ToLocal.ToString("s") + ": " + span);
		}

		private static bool CanServe(BridgeContract contract, long requestId, Action<JObject> reply)
		{
			string detail;
			if (BridgeFeedGuard.IsSimulated(out detail))
			{
				reply(BridgeMessages.Error(requestId, BridgeCodes.SimulatedFeed, detail));
				return false;
			}
			if (!BridgeFeedGuard.IsDataConnected(contract.Instrument))
			{
				reply(BridgeMessages.Error(requestId, BridgeCodes.DataDisconnected, "price feed is not connected"));
				return false;
			}
			return true;
		}

		private bool Accept(HistoryResult result, BridgeContract contract, long requestId, Action<JObject> reply)
		{
			if (result.Code != null)
			{
				reply(BridgeMessages.Error(requestId, result.Code, result.Detail));
				return false;
			}
			if (!BridgeFeedGuard.IsDataConnected(contract.Instrument))
			{
				reply(BridgeMessages.Error(requestId, BridgeCodes.DataDisconnected,
					"price feed disconnected during history"));
				return false;
			}
			return true;
		}

		private async Task<HistoryResult> Request(BarsRequest request, CancellationToken token)
		{
			TaskCompletionSource<HistoryResult> completion = new TaskCompletionSource<HistoryResult>();
			request.Request((sent, code, detail) => completion.TrySetResult(
				new HistoryResult(code == ErrorCode.NoError ? null : BridgeCodes.RequestFailed,
					code == ErrorCode.NoError ? null : Detail(detail, code), code == ErrorCode.NoError ? sent.Bars : null)));
			Task finished = await Task.WhenAny(completion.Task, Task.Delay(timeoutMs, token)).ConfigureAwait(false);
			return finished == completion.Task ? completion.Task.Result : new HistoryResult(
				BridgeCodes.RequestTimeout, "history request timed out", null);
		}

		private static void SendBars(long requestId, BridgeContract contract, BridgeClock clock, long start, long end,
			Bars bars, Action<JObject> reply)
		{
			List<JObject> selected = new List<JObject>();
			if (bars != null)
			{
				long newest = NewestInRange(bars, start, end);
				bool incompleteClock = !clock.HasTick && end > BridgeTime.UtcNowNs - 120L * TimeSpan.TicksPerSecond * 100;
				for (int index = 0; index < bars.Count; index++)
				{
					long openNs = BridgeTime.BarOpenNs(bars.GetTime(index));
					if (openNs < start || openNs >= end || !IsClosed(clock, openNs, incompleteClock, newest))
						continue;
					JObject bar = BridgeBar.FromSeries(bars.BarsSeries, index, contract.Instrument,
						contract.Expiry, "history");
					if (bar != null)
						selected.Add(bar);
				}
			}
			SendChunks(requestId, selected, reply);
		}

		private static long NewestInRange(Bars bars, long start, long end)
		{
			long newest = long.MinValue;
			for (int index = 0; index < bars.Count; index++)
			{
				long openNs = BridgeTime.BarOpenNs(bars.GetTime(index));
				if (openNs >= start && openNs < end && openNs > newest)
					newest = openNs;
			}
			return newest;
		}

		private static bool IsClosed(BridgeClock clock, long openNs, bool incompleteClock, long newest)
		{
			if (clock.HasTick)
				return clock.IsClosed(openNs, 0);
			return !incompleteClock || openNs != newest;
		}

		private static void SendChunks(long requestId, List<JObject> selected, Action<JObject> reply)
		{
			selected.Sort((left, right) => ((long)left["ts"]).CompareTo((long)right["ts"]));
			for (int offset = 0; offset < selected.Count; offset += BridgeMessages.MaxHistoryChunk)
			{
				int size = Math.Min(BridgeMessages.MaxHistoryChunk, selected.Count - offset);
				reply(BridgeMessages.HistoryChunk(requestId, selected.GetRange(offset, size)));
			}
			long? first = selected.Count == 0 ? (long?)null : (long)selected[0]["ts"];
			long? last = selected.Count == 0 ? (long?)null : (long)selected[selected.Count - 1]["ts"];
			reply(BridgeMessages.HistoryEnd(requestId, selected.Count, first, last));
		}

		private static BarsRequest CreateRequest(BridgeContract contract, long start, long end)
		{
			// NinjaTrader reads these as trading dates, and an evening session belongs to the next
			// trading date. It returns a weekend or holiday evening only when the request starts
			// several days earlier. SendBars keeps only the bars inside the requested interval.
			DateTime from = BridgeTime.ToLocal(BridgeTime.FromNs(start)).Date.AddDays(-DaysBefore);
			DateTime to = BridgeTime.ToLocal(BridgeTime.FromNs(end)).Date.AddDays(DaysAfter);
			// A date past the current trading date makes NinjaTrader download only up to yesterday.
			DateTime current = CurrentTradingDate(contract.Hours);
			if (to > current)
				to = current;
			if (from > to)
				from = to;
			return new BarsRequest(contract.Instrument, from, to)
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

		private static DateTime CurrentTradingDate(TradingHours hours)
		{
			SessionIterator sessions = new SessionIterator(hours);
			sessions.GetNextSession(BridgeTime.ToLocal(DateTime.UtcNow), true);
			return sessions.ActualTradingDayExchange.Date;
		}

		private static string Detail(string detail, ErrorCode code)
		{
			return string.IsNullOrEmpty(detail) ? "history request failed: " + code : detail;
		}

		private sealed class HistoryResult
		{
			public HistoryResult(string code, string detail, Bars bars)
			{
				Code = code;
				Detail = detail;
				Bars = bars;
			}

			public string Code { get; private set; }
			public string Detail { get; private set; }
			public Bars Bars { get; private set; }
		}
	}
}
