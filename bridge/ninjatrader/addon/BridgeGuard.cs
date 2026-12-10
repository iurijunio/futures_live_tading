using System;

namespace NinjaTrader.NinjaScript.AddOns.Bridge
{
	internal static class BridgeGuard
	{
		public static void Run(string context, Action action)
		{
			try
			{
				action();
			}
			catch (Exception error)
			{
				BridgeLog.Error(context + ": " + error);
			}
		}

		public static void Run(string context, Action action, Action<Exception> onError)
		{
			try
			{
				action();
			}
			catch (Exception error)
			{
				onError(error);
			}
		}
	}
}
