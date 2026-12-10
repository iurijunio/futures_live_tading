using System;
using System.Windows;

namespace NinjaTrader.NinjaScript.AddOns.Bridge
{
	internal static class BridgeLog
	{
		private static Action<string> writer;

		public static void Attach(Action<string> print)
		{
			writer = print;
		}

		public static void Info(string message)
		{
			Write("NtBridge: " + message);
		}

		public static void Error(string message)
		{
			Write("NtBridge error: " + message);
		}

		private static void Write(string line)
		{
			Action<string> current = writer;
			if (current == null)
				return;
			try
			{
				if (Application.Current == null || Application.Current.Dispatcher.CheckAccess())
					current(line);
				else
					Application.Current.Dispatcher.BeginInvoke(new Action(() => current(line)));
			}
			catch (Exception error)
			{
				System.Diagnostics.Debug.WriteLine(line + " (" + error.Message + ")");
			}
		}
	}
}
