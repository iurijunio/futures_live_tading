using System;
using System.Diagnostics;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal sealed class BridgeClock
	{
		private readonly object gate = new object();
		private DateTime lastTickUtc;
		private long lastTickStamp;

		public bool HasTick { get; private set; }

		public long LastTickNs
		{
			get
			{
				lock (gate)
					return HasTick ? BridgeTime.ToNs(lastTickUtc) : 0;
			}
		}

		public DateTime DataTimeUtc
		{
			get
			{
				lock (gate)
				{
					if (!HasTick)
						return DateTime.UtcNow;
					long elapsed = Stopwatch.GetTimestamp() - lastTickStamp;
					return lastTickUtc.AddTicks(elapsed * TimeSpan.TicksPerSecond / Stopwatch.Frequency);
				}
			}
		}

		public void NoteTick(DateTime tickLocal)
		{
			lock (gate)
			{
				lastTickUtc = BridgeTime.ToUtc(tickLocal);
				lastTickStamp = Stopwatch.GetTimestamp();
				HasTick = true;
			}
		}

		public bool IsClosed(long barOpenNs, int toleranceMs)
		{
			DateTime close = BridgeTime.BarCloseUtc(barOpenNs);
			return HasTick && DataTimeUtc >= close.AddMilliseconds(toleranceMs);
		}

		public long CloseDelayMs(long barOpenNs)
		{
			TimeSpan delay = DataTimeUtc - BridgeTime.BarCloseUtc(barOpenNs);
			return delay.Ticks <= 0 ? 0 : delay.Ticks / TimeSpan.TicksPerMillisecond;
		}
	}
}
