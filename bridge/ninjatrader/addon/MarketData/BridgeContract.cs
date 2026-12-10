using System;
using System.Globalization;
using System.Text.RegularExpressions;
using NinjaTrader.Cbi;
using NinjaTrader.Data;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal sealed class BridgeContract
	{
		private static readonly Regex SymbolPattern = new Regex(@"^[A-Z0-9]{1,10}$", RegexOptions.CultureInvariant);

		private BridgeContract(Instrument instrument, TradingHours hours, string expiry)
		{
			Instrument = instrument;
			Hours = hours;
			Expiry = expiry;
		}

		public Instrument Instrument { get; private set; }
		public TradingHours Hours { get; private set; }
		public string Expiry { get; private set; }

		public static string Resolve(string symbol, string expiry, BridgeConfig config, out BridgeContract contract)
		{
			contract = null;
			if (string.IsNullOrEmpty(symbol) || !SymbolPattern.IsMatch(symbol))
				return BridgeCodes.UnknownContract;
			int year;
			int month;
			if (!ParseExpiry(expiry, out year, out month))
				return BridgeCodes.UnknownContract;
			string name = string.Format(CultureInfo.InvariantCulture, "{0} {1:00}-{2:00}", symbol, month, year % 100);
			Instrument instrument = Find(name);
			if (instrument == null)
				return BridgeCodes.UnknownContract;
			if (instrument.Expiry != DateTime.MinValue && instrument.Expiry.Date < DateTime.UtcNow.Date)
				return BridgeCodes.ExpiredContract;
			TradingHours hours = FindHours(symbol, config);
			if (hours == null)
				return BridgeCodes.UnknownContract;
			contract = new BridgeContract(instrument, hours, expiry);
			return null;
		}

		private static Instrument Find(string name)
		{
			try
			{
				return Instrument.GetInstrument(name, false);
			}
			catch (ArgumentException)
			{
				return null;
			}
		}

		private static TradingHours FindHours(string symbol, BridgeConfig config)
		{
			string configured = config == null ? null : config.HoursFor(symbol);
			if (!string.IsNullOrEmpty(configured))
				return TradingHours.Get(configured);
			return TradingHours.Get(symbol + " ETH") ?? TradingHours.Get("CME " + symbol + " ETH");
		}

		private static bool ParseExpiry(string expiry, out int year, out int month)
		{
			year = 0;
			month = 0;
			if (expiry == null || expiry.Length != 7 || expiry[4] != '-')
				return false;
			return int.TryParse(expiry.Substring(0, 4), NumberStyles.None, CultureInfo.InvariantCulture, out year) &&
				int.TryParse(expiry.Substring(5, 2), NumberStyles.None, CultureInfo.InvariantCulture, out month) &&
				year >= 2000 && month >= 1 && month <= 12;
		}
	}
}
