using System;
using System.Collections.Generic;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace NinjaTrader.NinjaScript.AddOns.Bridge.Protocol
{
	internal static class BridgeFrames
	{
		public const int HeaderBytes = 4;
		public const int MaxFrameBytes = 1024 * 1024;

		public static byte[] Encode(JObject message)
		{
			byte[] payload = Encoding.UTF8.GetBytes(message.ToString(Formatting.None));
			if (payload.Length > MaxFrameBytes)
				throw new BridgeProtocolException(BridgeCodes.RequestFailed, "frame exceeds " + MaxFrameBytes + " bytes");
			byte[] frame = new byte[HeaderBytes + payload.Length];
			frame[0] = (byte)(payload.Length >> 24);
			frame[1] = (byte)(payload.Length >> 16);
			frame[2] = (byte)(payload.Length >> 8);
			frame[3] = (byte)payload.Length;
			Buffer.BlockCopy(payload, 0, frame, HeaderBytes, payload.Length);
			return frame;
		}
	}

	internal sealed class BridgeFrameDecoder
	{
		private readonly List<byte> buffer = new List<byte>();

		public IList<byte[]> Feed(byte[] chunk, int count)
		{
			buffer.AddRange(new ArraySegment<byte>(chunk, 0, count));
			List<byte[]> frames = new List<byte[]>();
			while (buffer.Count >= BridgeFrames.HeaderBytes)
			{
				int size = (buffer[0] << 24) | (buffer[1] << 16) | (buffer[2] << 8) | buffer[3];
				if (size < 0 || size > BridgeFrames.MaxFrameBytes)
					throw new BridgeProtocolException(BridgeCodes.RequestFailed, "invalid frame length: " + size);
				int end = BridgeFrames.HeaderBytes + size;
				if (buffer.Count < end)
					break;
				byte[] payload = new byte[size];
				buffer.CopyTo(BridgeFrames.HeaderBytes, payload, 0, size);
				buffer.RemoveRange(0, end);
				frames.Add(payload);
			}
			return frames;
		}
	}
}
