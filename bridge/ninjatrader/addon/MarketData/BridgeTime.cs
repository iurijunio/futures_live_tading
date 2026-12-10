using System;
using NinjaTrader.Core;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal static class BridgeTime
	{
		private static readonly long EpochTicks = new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc).Ticks;

		public static TimeZoneInfo Zone
		{
			get { return Globals.GeneralOptions.TimeZoneInfo; }
		}

		public static long UtcNowNs
		{
			get { return ToNs(DateTime.UtcNow); }
		}

		public static DateTime ToUtc(DateTime local)
		{
			if (local.Kind == DateTimeKind.Utc)
				return local;
			return TimeZoneInfo.ConvertTimeToUtc(DateTime.SpecifyKind(local, DateTimeKind.Unspecified), Zone);
		}

		public static DateTime ToLocal(DateTime utc)
		{
			return TimeZoneInfo.ConvertTimeFromUtc(DateTime.SpecifyKind(utc, DateTimeKind.Utc), Zone);
		}

		public static long ToNs(DateTime utc)
		{
			return (DateTime.SpecifyKind(utc, DateTimeKind.Utc).Ticks - EpochTicks) * 100;
		}

		public static DateTime FromNs(long ns)
		{
			return new DateTime(EpochTicks + ns / 100, DateTimeKind.Utc);
		}

		public static long BarOpenNs(DateTime closeLocal)
		{
			return ToNs(ToUtc(closeLocal).AddMinutes(-1));
		}

		public static DateTime BarCloseUtc(long openNs)
		{
			return FromNs(openNs).AddMinutes(1);
		}

		public static long TickBarOpenNs(DateTime tickLocal)
		{
			DateTime utc = ToUtc(tickLocal);
			DateTime minute = utc.AddTicks(-(utc.Ticks % TimeSpan.TicksPerMinute));
			return ToNs(minute.AddMinutes(-1));
		}
	}
}
