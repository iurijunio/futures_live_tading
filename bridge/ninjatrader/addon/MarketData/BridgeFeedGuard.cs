using System;
using NinjaTrader.Cbi;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.MarketData
{
	internal static class BridgeFeedGuard
	{
		public static bool IsSimulated(out string detail)
		{
			detail = null;
			lock (Connection.Connections)
			{
				foreach (Connection connection in Connection.Connections)
				{
					if (connection == null || connection.Options == null || !IsActive(connection))
						continue;
					if (connection.Options.Provider == Provider.Simulator ||
						connection.Options.Provider == Provider.Playback)
					{
						detail = "provider type " + connection.Options.Provider;
						return true;
					}
				}
			}
			Connection playback = Connection.PlaybackConnection;
			if (playback != null && IsActive(playback))
			{
				detail = "playback connection is active";
				return true;
			}
			return false;
		}

		public static bool IsDataConnected(Instrument instrument)
		{
			if (instrument == null)
				return false;
			try
			{
				Connection connection = instrument.GetMarketDataConnection();
				return connection != null && IsActive(connection);
			}
			catch (InvalidOperationException error)
			{
				BridgeLog.Error("market data connection lookup: " + error.Message);
				return false;
			}
		}

		public static bool AnyDataConnected()
		{
			lock (Connection.Connections)
			{
				foreach (Connection connection in Connection.Connections)
				{
					if (connection != null && IsActive(connection))
						return true;
				}
			}
			return false;
		}

		public static string ConnectionName()
		{
			lock (Connection.Connections)
			{
				foreach (Connection connection in Connection.Connections)
				{
					if (connection == null || connection.Options == null || !IsActive(connection))
						continue;
					return connection.Options.Name ?? "unnamed";
				}
			}
			return "none";
		}

		public static string ConnectionName(Instrument instrument)
		{
			if (instrument == null)
				return "none";
			try
			{
				Connection connection = instrument.GetMarketDataConnection();
				if (connection == null || connection.Options == null)
					return "none";
				return connection.Options.Name ?? "unnamed";
			}
			catch (InvalidOperationException error)
			{
				BridgeLog.Error("connection name lookup: " + error.Message);
				return "none";
			}
		}

		private static bool IsActive(Connection connection)
		{
			return connection.Status == ConnectionStatus.Connected &&
				connection.PriceStatus != ConnectionStatus.Disconnected &&
				connection.PriceStatus != ConnectionStatus.ConnectionLost;
		}
	}
}
