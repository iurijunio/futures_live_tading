using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.Protocol
{
	internal static class BridgeCodes
	{
		public const string BadToken = "bad_token";
		public const string BadVersion = "bad_version";
		public const string UnknownContract = "unknown_contract";
		public const string ExpiredContract = "expired_contract";
		public const string RequestFailed = "request_failed";
		public const string RequestTimeout = "request_timeout";
		public const string DataDisconnected = "data_disconnected";
		public const string SimulatedFeed = "simulated_feed";
		public const string InvalidBar = "invalid_bar";
	}

	internal sealed class BridgeProtocolException : Exception
	{
		public BridgeProtocolException(string code, string detail, Exception inner = null) : base(detail, inner)
		{
			Code = code;
		}

		public string Code { get; private set; }
	}

	internal sealed class BridgeRequest
	{
		public BridgeRequest(string type, JObject fields)
		{
			Type = type;
			Fields = fields;
		}

		public string Type { get; private set; }
		public JObject Fields { get; private set; }
	}

	internal static class BridgeMessages
	{
		private static readonly UTF8Encoding StrictUtf8 = new UTF8Encoding(false, true);

		public const int ProtocolVersion = 1;
		public const int SchemaVersion = 2;
		public const int MaxHistoryChunk = 1000;

		public static JObject New(string type)
		{
			return new JObject
			{
				{ "type", type },
				{ "protocol_version", ProtocolVersion }
			};
		}

		public static JObject Welcome()
		{
			return New("welcome");
		}

		public static JObject Heartbeat()
		{
			return New("heartbeat");
		}

		public static JObject Error(long? requestId, string code, string detail)
		{
			JObject message = New("error");
			message["request_id"] = requestId.HasValue ? new JValue(requestId.Value) : JValue.CreateNull();
			message["code"] = code;
			message["detail"] = detail ?? string.Empty;
			return message;
		}

		public static JObject Subscribed(long requestId, string symbol, string expiry)
		{
			JObject message = New("subscribed");
			message["request_id"] = requestId;
			message["symbol"] = symbol;
			message["expiry"] = expiry;
			return message;
		}

		public static JObject LateTick(string symbol, string expiry, long barTs)
		{
			JObject message = New("late_tick");
			message["symbol"] = symbol;
			message["expiry"] = expiry;
			message["bar_ts"] = barTs;
			return message;
		}

		public static JObject FeedStatus(string connection, bool connected, bool delayed, long? lastTickTs)
		{
			JObject message = New("feed_status");
			message["connection"] = connection ?? string.Empty;
			message["connected"] = connected;
			message["delayed"] = delayed;
			message["last_tick_ts"] = lastTickTs.HasValue ? new JValue(lastTickTs.Value) : JValue.CreateNull();
			return message;
		}

		public static JObject HistoryChunk(long requestId, IList<JObject> bars)
		{
			JObject message = New("history_chunk");
			message["request_id"] = requestId;
			message["bars"] = new JArray(bars);
			return message;
		}

		public static JObject HistoryEnd(long requestId, int count, long? firstTs, long? lastTs)
		{
			JObject message = New("history_end");
			message["request_id"] = requestId;
			message["count"] = count;
			message["first_ts"] = firstTs.HasValue ? new JValue(firstTs.Value) : JValue.CreateNull();
			message["last_ts"] = lastTs.HasValue ? new JValue(lastTs.Value) : JValue.CreateNull();
			return message;
		}

		public static JObject Bar(JObject bar, long closeDelayMs)
		{
			JObject message = New("bar");
			message["bar"] = bar;
			message["close_delay_ms"] = closeDelayMs;
			return message;
		}

		public static BridgeRequest Parse(byte[] payload)
		{
			JObject root = ParseJson(payload);
			string type = RequiredString(root, "type");
			int version = RequiredInt(root, "protocol_version");
			if (version != ProtocolVersion)
				throw new BridgeProtocolException(BridgeCodes.BadVersion, "unknown protocol version: " + version);
			if (!IsRequestType(type))
				throw new BridgeProtocolException(BridgeCodes.RequestFailed, "unknown message type: " + type);
			return new BridgeRequest(type, root);
		}

		public static string Text(BridgeRequest request, string field)
		{
			return RequiredString(request.Fields, field);
		}

		public static long Number(BridgeRequest request, string field)
		{
			return RequiredLong(request.Fields, field);
		}

		private static JObject ParseJson(byte[] payload)
		{
			try
			{
				return JObject.Parse(StrictUtf8.GetString(payload));
			}
			catch (JsonException error)
			{
				throw new BridgeProtocolException(BridgeCodes.RequestFailed, "invalid JSON", error);
			}
			catch (DecoderFallbackException error)
			{
				throw new BridgeProtocolException(BridgeCodes.RequestFailed, "invalid UTF-8", error);
			}
		}

		private static bool IsRequestType(string type)
		{
			return type == "hello" || type == "history_request" || type == "subscribe" ||
				type == "unsubscribe" || type == "heartbeat";
		}

		private static string RequiredString(JObject root, string name)
		{
			JToken token = Require(root, name, JTokenType.String);
			try
			{
				return token.Value<string>();
			}
			catch (FormatException error)
			{
				throw Invalid(name, error);
			}
		}

		private static int RequiredInt(JObject root, string name)
		{
			JToken token = Require(root, name, JTokenType.Integer);
			try
			{
				return token.Value<int>();
			}
			catch (Exception error)
			{
				throw Invalid(name, error);
			}
		}

		private static long RequiredLong(JObject root, string name)
		{
			JToken token = Require(root, name, JTokenType.Integer);
			try
			{
				return token.Value<long>();
			}
			catch (Exception error)
			{
				throw Invalid(name, error);
			}
		}

		private static JToken Require(JObject root, string name, JTokenType type)
		{
			JToken token = root[name];
			if (token == null || token.Type != type)
				throw new BridgeProtocolException(BridgeCodes.RequestFailed, "missing or invalid " + name);
			return token;
		}

		private static BridgeProtocolException Invalid(string name, Exception error)
		{
			return new BridgeProtocolException(BridgeCodes.RequestFailed, "out of range " + name, error);
		}
	}
}
