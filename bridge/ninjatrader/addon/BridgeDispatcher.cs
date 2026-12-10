using System;
using System.Windows;
using System.Windows.Threading;

namespace NinjaTrader.NinjaScript.AddOns.Bridge
{
	internal static class BridgeDispatcher
	{
		public static void Post(Action action)
		{
			if (action == null)
				throw new ArgumentNullException("action");
			Dispatcher dispatcher = Current();
			Action guarded = () => BridgeGuard.Run("dispatcher action", action);
			if (dispatcher == null || dispatcher.CheckAccess())
				guarded();
			else
				dispatcher.BeginInvoke(guarded);
		}

		public static DispatcherTimer CreateTimer(TimeSpan interval, EventHandler handler)
		{
			DispatcherTimer timer = new DispatcherTimer(DispatcherPriority.Normal, Current())
			{
				Interval = interval
			};
			timer.Tick += handler;
			return timer;
		}

		private static Dispatcher Current()
		{
			if (Application.Current != null)
				return Application.Current.Dispatcher;
			return NinjaTrader.Core.Globals.MainThreadDispatcher;
		}
	}
}
