using System;
using System.Collections.Generic;
using System.IO;
using System.Net;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.Protocol
{
	internal sealed class BridgeConfig
	{
		private BridgeConfig()
		{
		}

		public bool Enabled { get; private set; }
		public string Host { get; private set; }
		public int Port { get; private set; }
		public string Token { get; private set; }
		public int HelloTimeoutMs { get; private set; }
		public int HeartbeatIntervalMs { get; private set; }
		public int HeartbeatTimeoutMs { get; private set; }
		public int HistoryTimeoutMs { get; private set; }
		public int BarCloseToleranceMs { get; private set; }
		public IDictionary<string, string> TradingHours { get; private set; }
		public string Path { get; private set; }

		public static BridgeConfig Load(string userDataDir)
		{
			string path = System.IO.Path.Combine(userDataDir ?? string.Empty, "bridge-addon.json");
			JObject root = Read(path);
			BridgeConfig config = new BridgeConfig
			{
				Enabled = ReadBool(root, "enabled", true),
				Host = ReadText(root, "host", "127.0.0.1"),
				Port = ReadInt(root, "port", 9090),
				Token = ReadText(root, "token", string.Empty),
				HelloTimeoutMs = ReadInt(root, "hello_timeout_ms", 10000),
				HeartbeatIntervalMs = ReadInt(root, "heartbeat_interval_ms", 5000),
				HeartbeatTimeoutMs = ReadInt(root, "heartbeat_timeout_ms", 15000),
				HistoryTimeoutMs = ReadInt(root, "history_timeout_ms", 30000),
				BarCloseToleranceMs = ReadInt(root, "bar_close_tolerance_ms", 1000),
				TradingHours = ReadHours(root),
				Path = path
			};
			Validate(config);
			return config;
		}

		public bool IsLoopbackAddress()
		{
			IPAddress address;
			if (IPAddress.TryParse(Host, out address))
				return IPAddress.IsLoopback(address);
			return string.Equals(Host, "localhost", StringComparison.OrdinalIgnoreCase);
		}

		public string HoursFor(string symbol)
		{
			string template;
			return TradingHours.TryGetValue(symbol, out template) ? template : null;
		}

		private static JObject Read(string path)
		{
			if (!File.Exists(path))
				return new JObject();
			try
			{
				return JObject.Parse(File.ReadAllText(path));
			}
			catch (JsonException error)
			{
				throw new InvalidDataException("cannot parse " + path + ": " + error.Message, error);
			}
			catch (IOException error)
			{
				throw new InvalidDataException("cannot read " + path + ": " + error.Message, error);
			}
			catch (UnauthorizedAccessException error)
			{
				throw new InvalidDataException("cannot read " + path + ": " + error.Message, error);
			}
		}

		private static void Validate(BridgeConfig config)
		{
			if (string.IsNullOrWhiteSpace(config.Host))
				config.Host = "127.0.0.1";
			if (config.Port < 1 || config.Port > 65535)
				throw new InvalidDataException("bridge port must be between 1 and 65535");
			if (!config.IsLoopbackAddress() && string.IsNullOrEmpty(config.Token))
				throw new InvalidDataException("a non-loopback listen address requires a token");
			if (config.HelloTimeoutMs < 100 || config.HeartbeatIntervalMs < 100 ||
				config.HeartbeatTimeoutMs < config.HeartbeatIntervalMs * 2)
				throw new InvalidDataException("invalid timing in " + config.Path);
			if (config.HistoryTimeoutMs < 100 || config.BarCloseToleranceMs < 0)
				throw new InvalidDataException("invalid timing in " + config.Path);
		}

		private static IDictionary<string, string> ReadHours(JObject root)
		{
			Dictionary<string, string> hours = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
			JToken token = root["trading_hours"];
			if (token != null && token.Type == JTokenType.Object)
			{
				foreach (JProperty property in ((JObject)token).Properties())
				{
					if (property.Value.Type == JTokenType.String)
						hours[property.Name] = property.Value.Value<string>();
				}
			}
			return hours;
		}

		private static string ReadText(JObject root, string name, string fallback)
		{
			JToken token = root[name];
			return token == null || token.Type != JTokenType.String ? fallback : token.Value<string>();
		}

		private static int ReadInt(JObject root, string name, int fallback)
		{
			JToken token = root[name];
			return token == null || token.Type != JTokenType.Integer ? fallback : token.Value<int>();
		}

		private static bool ReadBool(JObject root, string name, bool fallback)
		{
			JToken token = root[name];
			return token == null || token.Type != JTokenType.Boolean ? fallback : token.Value<bool>();
		}
	}
}
