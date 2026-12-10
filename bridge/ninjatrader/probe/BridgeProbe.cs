using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.Gui;
using NinjaTrader.Gui.Tools;
using NinjaTrader.NinjaScript;

namespace NinjaTrader.NinjaScript.AddOns
{
	internal static class ProbeConfig
	{
		public const int LiveBarsBack = 100;
		public const string CurrentInstrument = "MNQ 03-27";
		public const string ExpiredInstrument = "MNQ 09-26";
		public const string TradingHoursTemplate = "CME US Index Futures ETH";
		public const int RequestTimeoutMs = 30000;
		public const int TickLogMs = 5000;
	}

	internal static class ProbeLog
	{
		private const int MaxQueuedLines = 5000;
		private static readonly string LogPath = Path.Combine(NinjaTrader.Core.Globals.UserDataDir, "bridge-probe.jsonl");
		private static readonly BlockingCollection<string> Queue = new BlockingCollection<string>(MaxQueuedLines);
		private static Action<string> errorReporter;
		private static Task writer;

		public static TimeZoneInfo Zone => NinjaTrader.Core.Globals.GeneralOptions.TimeZoneInfo;

		public static void Start(Action<string> reportError)
		{
			if (writer != null)
				return;
			errorReporter = reportError;
			writer = Task.Factory.StartNew((Action)Drain, TaskCreationOptions.LongRunning);
		}

		public static void Flush()
		{
			if (writer == null)
				return;
			Queue.CompleteAdding();
			if (!writer.Wait(TimeSpan.FromSeconds(2)))
				Report("writer did not flush within 2 s");
			writer = null;
		}

		public static void Write(string eventName, params object[] fields)
		{
			var line = new StringBuilder();
			line.Append('{').Append(Pair("event", eventName)).Append(',')
				.Append(Pair("pc_time_utc", DateTime.UtcNow));
			for (int index = 0; index + 1 < fields.Length; index += 2)
				line.Append(',').Append(Pair((string)fields[index], fields[index + 1]));
			line.Append('}');
			if (Queue.IsAddingCompleted)
				return;
			if (!Queue.TryAdd(line.ToString()))
				Report("log queue full, one line dropped");
		}

		private static void Drain()
		{
			foreach (string line in Queue.GetConsumingEnumerable())
			{
				try { File.AppendAllText(LogPath, line + Environment.NewLine, new UTF8Encoding(false)); }
				catch (Exception error) { Report("cannot write " + LogPath + ": " + error.Message); }
			}
		}

		private static void Report(string error)
		{
			try { errorReporter?.Invoke(error); }
			catch (Exception) { /* swallow: error reporting must not stop the writer or reach NinjaTrader */ }
		}

		public static DateTime ToUtc(DateTime value)
		{
			if (value.Kind == DateTimeKind.Utc)
				return value;
			return TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(value, DateTimeKind.Unspecified), Zone);
		}

		public static object Utc(DateTime value)
		{
			if (value == DateTime.MinValue)
				return null;
			try { return ToUtc(value).ToString("o", CultureInfo.InvariantCulture); }
			catch (Exception error) { return "conversion_error: " + error.Message; }
		}

		public static object LagMs(DateTime value)
		{
			if (value == DateTime.MinValue)
				return null;
			try { return (long)Math.Round((DateTime.UtcNow - ToUtc(value)).TotalMilliseconds); }
			catch (Exception error) { return "conversion_error: " + error.Message; }
		}

		private static string Pair(string name, object value)
		{
			return Quote(name) + ":" + Value(value);
		}

		private static string Value(object value)
		{
			if (value == null)
				return "null";
			if (value is string text)
				return Quote(text);
			if (value is DateTime time)
				return Quote(time.ToString("o", CultureInfo.InvariantCulture));
			if (value is bool flag)
				return flag ? "true" : "false";
			if (value is double number)
				return number.ToString("R", CultureInfo.InvariantCulture);
			if (value is IFormattable formattable)
				return formattable.ToString(null, CultureInfo.InvariantCulture);
			return Quote(value.ToString());
		}

		private static string Quote(string text)
		{
			var result = new StringBuilder("\"");
			foreach (char character in text ?? string.Empty)
			{
				if (character == '"' || character == '\\')
					result.Append('\\').Append(character);
				else if (character == '\n')
					result.Append("\\n");
				else if (character == '\r')
					result.Append("\\r");
				else if (character == '\t')
					result.Append("\\t");
				else if (character < ' ')
					result.Append("\\u").Append(((int)character).ToString("x4", CultureInfo.InvariantCulture));
				else
					result.Append(character);
			}
			return result.Append('"').ToString();
		}
	}

	public class BridgeProbe : AddOnBase
	{
		private NTMenuItem rootMenu;
		private BarsRequest liveRequest;
		private Instrument liveInstrument;
		private readonly Dictionary<string, DateTime> lastTicks = new Dictionary<string, DateTime>();
		private DateTime lastTickLogUtc;
		private bool eventsHooked;

		protected override void OnStateChange()
		{
			if (State == State.SetDefaults)
			{
				Name = "BridgeProbe";
				Description = "Throwaway market-data probe. No orders, accounts or listeners.";
			}
			else if (State == State.Terminated)
				Stop();
		}

		protected override void OnWindowCreated(Window created)
		{
			ProbeLog.Start(error => Application.Current.Dispatcher.InvokeAsync(
				() => Print("BridgeProbe log error: " + error)));
			ControlCenter center = created as ControlCenter;
			if (center == null)
				return;
			NTMenuItem parent = center.FindFirst("ControlCenterMenuItemNew") as NTMenuItem;
			if (parent == null)
				return;
			rootMenu = new NTMenuItem
			{
				Header = "Bridge probe",
				Style = Application.Current.TryFindResource("MainMenuItem") as Style
			};
			rootMenu.Items.Add(Menu("1. Subscribe 1-minute MNQ bars", OnSubscribe));
			rootMenu.Items.Add(Menu("2. History: current MNQ", OnHistoryCurrent));
			rootMenu.Items.Add(Menu("3. Log connection and tick lag", OnLogConnection));
			rootMenu.Items.Add(Menu("4. History: expired MNQ", OnHistoryExpired));
			parent.Items.Add(rootMenu);
			HookConnections();
		}

		protected override void OnWindowDestroyed(Window destroyed)
		{
			ControlCenter center = destroyed as ControlCenter;
			if (center == null || rootMenu == null)
				return;
			NTMenuItem parent = center.FindFirst("ControlCenterMenuItemNew") as NTMenuItem;
			if (parent != null)
				parent.Items.Remove(rootMenu);
			rootMenu = null;
			Stop();
		}

		private static NTMenuItem Menu(string header, RoutedEventHandler handler)
		{
			var item = new NTMenuItem { Header = header };
			item.Click += handler;
			return item;
		}

		private void Stop()
		{
			Unsubscribe();
			UnhookConnections();
			ProbeLog.Flush();
		}

		private void HookConnections()
		{
			if (eventsHooked)
				return;
			Connection.ConnectionStatusUpdate += OnConnectionStatus;
			Connection.DelayedDataEventHandler += OnDelayedData;
			eventsHooked = true;
		}

		private void UnhookConnections()
		{
			if (!eventsHooked)
				return;
			Connection.ConnectionStatusUpdate -= OnConnectionStatus;
			Connection.DelayedDataEventHandler -= OnDelayedData;
			eventsHooked = false;
		}

		private void OnConnectionStatus(object sender, ConnectionStatusEventArgs args)
		{
			ProbeLog.Write("connection_status", "connection", ConnectionName(args.Connection),
				"status", args.Status, "price_status", args.PriceStatus,
				"previous_price_status", args.PreviousPriceStatus,
				"error_code", args.Error, "native_error", args.NativeError);
		}

		private void OnDelayedData(object sender, DelayedDataArgs args)
		{
			ProbeLog.Write("delayed_data_event", "connection", ConnectionName(args.Connection),
				"instrument", args.Instrument == null ? null : args.Instrument.FullName,
				"is_reset", args.IsReset, "is_cleared", args.IsCleared);
		}

		private void OnLogConnection(object sender, RoutedEventArgs e)
		{
			HookConnections();
			lock (Connection.Connections)
			{
				foreach (Connection connection in Connection.Connections)
					ProbeLog.Write("connection_snapshot", "connection", ConnectionName(connection),
						"status", connection.Status, "price_status", connection.PriceStatus,
						"time_zone", ProbeLog.Zone.Id);
			}
			DateTime tick = LastTick(ProbeConfig.CurrentInstrument);
			ProbeLog.Write("tick_snapshot", "instrument", ProbeConfig.CurrentInstrument,
				"last_tick_time_local", tick == DateTime.MinValue ? null : (object)tick,
				"last_tick_time_utc", ProbeLog.Utc(tick), "lag_ms", ProbeLog.LagMs(tick));
		}

		private void OnSubscribe(object sender, RoutedEventArgs e)
		{
			Instrument instrument = Instrument.GetInstrument(ProbeConfig.CurrentInstrument);
			TradingHours hours = TradingHours.Get(ProbeConfig.TradingHoursTemplate);
			if (instrument == null || hours == null)
			{
				ProbeError("subscribe", "instrument or trading hours template not found");
				return;
			}
			Unsubscribe();
			liveInstrument = instrument;
			liveInstrument.MarketDataUpdate += OnMarketData;
			liveRequest = Configure(new BarsRequest(instrument, ProbeConfig.LiveBarsBack), hours);
			liveRequest.Update += OnBarsUpdate;
			liveRequest.Request(OnLiveRequest);
		}

		private void OnLiveRequest(BarsRequest request, ErrorCode code, string message)
		{
			ProbeLog.Write("subscribe_result", "instrument", request.Instrument.FullName,
				"error_code", code, "detail", message,
				"bar_count", request.Bars == null ? 0 : request.Bars.Count,
				"tail", request.Bars == null ? null : Tail(request.Bars.BarsSeries, request.Bars.Count - 1),
				"time_zone", ProbeLog.Zone.Id, "merge_policy", request.MergePolicy,
				"trading_hours", request.TradingHours == null ? null : request.TradingHours.Name);
			if (code != ErrorCode.NoError || !ReferenceEquals(request, liveRequest))
				return;
		}

		private void Unsubscribe()
		{
			if (liveRequest != null)
			{
				liveRequest.Update -= OnBarsUpdate;
				liveRequest.Dispose();
			}
			if (liveInstrument != null)
				liveInstrument.MarketDataUpdate -= OnMarketData;
			liveRequest = null;
			liveInstrument = null;
		}

		private void OnBarsUpdate(object sender, BarsUpdateEventArgs args)
		{
			if (liveRequest == null || liveRequest.Bars == null || args.BarsSeries == null)
				return;
			Bars bars = liveRequest.Bars;
			int index = args.MaxIndex;
			if (index < 0 || index >= args.BarsSeries.Count)
				return;
			DateTime barTime = args.BarsSeries.GetTime(index);
			DateTime tick = LastTick(ProbeConfig.CurrentInstrument);
			ProbeLog.Write("bar_update", "instrument", bars.Instrument.FullName,
				"sender_type", sender == null ? null : sender.GetType().Name,
				"min_index", args.MinIndex, "series_count", args.BarsSeries.Count, "bars_count", bars.Count,
				"tail", Tail(args.BarsSeries, args.BarsSeries.Count - 1),
				"bar_index", index, "bar_time_local", barTime, "bar_time_utc", ProbeLog.Utc(barTime),
				"last_tick_time_local", tick == DateTime.MinValue ? null : (object)tick,
				"last_tick_time_utc", ProbeLog.Utc(tick), "lag_ms", ProbeLog.LagMs(tick),
				"time_zone", ProbeLog.Zone.Id, "merge_policy", liveRequest.MergePolicy,
				"trading_hours", bars.TradingHours == null ? null : bars.TradingHours.Name);
		}

		private static string Tail(BarsSeries series, int last)
		{
			var text = new StringBuilder();
			for (int i = Math.Max(0, last - 2); i <= last; i++)
				text.Append(i).Append(' ').Append(series.GetTime(i).ToString("HH:mm:ss"))
					.Append(" c=").Append(series.GetClose(i).ToString(CultureInfo.InvariantCulture))
					.Append(" v=").Append(series.GetVolume(i)).Append("; ");
			return text.ToString();
		}

		private void OnMarketData(object sender, MarketDataEventArgs args)
		{
			if (args.MarketDataType != MarketDataType.Last)
				return;
			DateTime now = DateTime.UtcNow;
			lock (lastTicks)
			{
				lastTicks[ProbeConfig.CurrentInstrument] = args.Time;
				if (now - lastTickLogUtc < TimeSpan.FromMilliseconds(ProbeConfig.TickLogMs))
					return;
				lastTickLogUtc = now;
			}
			ProbeLog.Write("market_data_last", "instrument", args.Instrument.FullName,
				"tick_time_local", args.Time, "tick_time_utc", ProbeLog.Utc(args.Time),
				"lag_ms", ProbeLog.LagMs(args.Time), "price", args.Last, "volume", args.Volume);
		}

		private DateTime LastTick(string instrument)
		{
			lock (lastTicks)
				return lastTicks.TryGetValue(instrument, out DateTime tick) ? tick : DateTime.MinValue;
		}

		private async void OnHistoryCurrent(object sender, RoutedEventArgs e)
		{
			await RunHistory("history_current", ProbeConfig.CurrentInstrument,
				DateTime.Now.AddDays(-3), DateTime.Now);
		}

		private async void OnHistoryExpired(object sender, RoutedEventArgs e)
		{
			Instrument instrument = Instrument.GetInstrument(ProbeConfig.ExpiredInstrument);
			if (instrument == null || instrument.Expiry == DateTime.MinValue)
			{
				ProbeError("history_expired", "expired instrument or its expiry not found");
				return;
			}
			await RunHistory("history_expired", ProbeConfig.ExpiredInstrument,
				instrument.Expiry.Date.AddMonths(-6), instrument.Expiry.Date.AddDays(1));
		}

		private async Task RunHistory(string probe, string instrumentName, DateTime from, DateTime to)
		{
			Instrument instrument = Instrument.GetInstrument(instrumentName);
			TradingHours hours = TradingHours.Get(ProbeConfig.TradingHoursTemplate);
			if (instrument == null || hours == null)
			{
				ProbeError(probe, "instrument or trading hours template not found");
				return;
			}
			BarsRequest request = NewRequest(instrument, hours, from, to);
			var reply = new TaskCompletionSource<HistoryReply>();
			try
			{
				request.Request((sent, code, message) => reply.TrySetResult(
					new HistoryReply { Probe = probe, Request = request, ErrorCode = code.ToString(), Message = message, Bars = sent.Bars }));
				Task completed = await Task.WhenAny(reply.Task, Task.Delay(ProbeConfig.RequestTimeoutMs)).ConfigureAwait(false);
				if (completed != reply.Task)
				{
					LogHistory(new HistoryReply { Probe = probe, Request = request,
						ErrorCode = "local_timeout", Bars = request.Bars });
					return;
				}
				LogHistory(await reply.Task.ConfigureAwait(false));
			}
			catch (Exception error) { ProbeError(probe, error.Message); }
			finally { request.Dispose(); }
		}

		private static BarsRequest NewRequest(Instrument instrument, TradingHours hours, DateTime from, DateTime to)
		{
			return Configure(new BarsRequest(instrument, from, to), hours);
		}

		private static BarsRequest Configure(BarsRequest request, TradingHours hours)
		{
			request.BarsPeriod = new BarsPeriod
			{
				BarsPeriodType = BarsPeriodType.Minute,
				Value = 1,
				MarketDataType = MarketDataType.Last
			};
			request.TradingHours = hours;
			request.MergePolicy = MergePolicy.DoNotMerge;
			request.LookupPolicy = LookupPolicies.Provider;
			request.IsResetOnNewTradingDay = false;
			return request;
		}

		private static void LogHistory(HistoryReply reply)
		{
			Bars bars = reply.Bars ?? reply.Request.Bars;
			int count = bars == null ? 0 : bars.Count;
			DateTime first = count > 0 ? bars.GetTime(0) : DateTime.MinValue;
			DateTime last = count > 0 ? bars.GetTime(count - 1) : DateTime.MinValue;
			ProbeLog.Write("history", "probe", reply.Probe,
				"instrument", reply.Request.Instrument.FullName,
				"error_code", reply.ErrorCode, "detail", reply.Message,
				"bar_count", count,
				"first_bar_local", count > 0 ? (object)first : null, "first_bar_utc", ProbeLog.Utc(first),
				"last_bar_local", count > 0 ? (object)last : null, "last_bar_utc", ProbeLog.Utc(last),
				"request_from_local", reply.Request.FromLocal, "request_to_local", reply.Request.ToLocal,
				"time_zone", ProbeLog.Zone.Id, "merge_policy", reply.Request.MergePolicy,
				"trading_hours", reply.Request.TradingHours == null ? null : reply.Request.TradingHours.Name,
				"lookup_policy", reply.Request.LookupPolicy,
				"market_data_type", reply.Request.BarsPeriod.MarketDataType);
		}

		private static string ConnectionName(Connection connection)
		{
			return connection == null || connection.Options == null ? null : connection.Options.Name;
		}

		private static void ProbeError(string probe, string detail)
		{
			ProbeLog.Write("probe_error", "probe", probe, "detail", detail, "time_zone", ProbeLog.Zone.Id);
		}

		private sealed class HistoryReply
		{
			public string Probe;
			public BarsRequest Request;
			public string ErrorCode;
			public string Message;
			public Bars Bars;
		}
	}
}
