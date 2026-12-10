using System;
using System.IO;
using System.Windows;

namespace NinjaTrader.NinjaScript.AddOns.Bridge
{
	internal static class BridgeLog
	{
		private const string FileName = "bridge-addon.log";
		private const long MaxFileBytes = 5 * 1024 * 1024;

		private static readonly object fileGate = new object();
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

		private static void Append(string line)
		{
			try
			{
				lock (fileGate)
				{
					FileInfo file = new FileInfo(Path.Combine(NinjaTrader.Core.Globals.UserDataDir, FileName));
					if (file.Exists && file.Length > MaxFileBytes)
						file.Delete();
					File.AppendAllText(file.FullName, DateTime.UtcNow.ToString("o") + " " + line + Environment.NewLine);
				}
			}
			catch (Exception error)
			{
				System.Diagnostics.Debug.WriteLine(line + " (" + error.Message + ")");
			}
		}

		private static void Write(string line)
		{
			Append(line);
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
