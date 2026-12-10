using System;
using Newtonsoft.Json.Linq;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal sealed class BridgeBarException : Exception
	{
		public BridgeBarException(string detail) : base(detail)
		{
		}
	}

	internal static class BridgeBar
	{
		public static JObject FromSeries(BarsSeries series, int index, Instrument instrument, string expiry, string source)
		{
			double tickSize = instrument.MasterInstrument == null ? 0 : instrument.MasterInstrument.TickSize;
			long? open = Scale(series.GetOpen(index), "open", tickSize);
			long? high = Scale(series.GetHigh(index), "high", tickSize);
			long? low = Scale(series.GetLow(index), "low", tickSize);
			long? close = Scale(series.GetClose(index), "close", tickSize);
			if (!open.HasValue || !high.HasValue || !low.HasValue || !close.HasValue)
				return null;
			long volume = series.GetVolume(index);
			long ts = BridgeTime.BarOpenNs(series.GetTime(index));
			CheckCoherent(open.Value, high.Value, low.Value, close.Value, volume);
			return new JObject
			{
				{ "schema_version", BridgeMessages.SchemaVersion },
				{ "symbol", instrument.MasterInstrument == null ? instrument.FullName : instrument.MasterInstrument.Name },
				{ "expiry", expiry },
				{ "ts", ts },
				{ "open", open.Value },
				{ "high", high.Value },
				{ "low", low.Value },
				{ "close", close.Value },
				{ "volume", volume },
				{ "source", source }
			};
		}

		public static bool IsUsablePrice(double value)
		{
			return !double.IsNaN(value) && !double.IsInfinity(value) && value > -1e300;
		}

		private static long? Scale(double price, string name, double tickSize)
		{
			if (!IsUsablePrice(price))
				return null;
			double scaled = price * 100.0;
			if (scaled > long.MaxValue || scaled < long.MinValue)
				throw new BridgeBarException(name + " out of int64 range");
			long rounded = (long)Math.Round(scaled, MidpointRounding.AwayFromZero);
			long grid = (long)Math.Round(tickSize * 100.0, MidpointRounding.AwayFromZero);
			if (grid <= 0)
				grid = 1;
			if (rounded % grid != 0)
				throw new BridgeBarException(name + " is off the tick grid");
			return rounded;
		}

		private static void CheckCoherent(long open, long high, long low, long close, long volume)
		{
			if (volume < 0)
				throw new BridgeBarException("negative volume");
			if (high < Math.Max(open, close) || low > Math.Min(open, close) || high < low)
				throw new BridgeBarException("incoherent OHLC");
		}
	}
}
