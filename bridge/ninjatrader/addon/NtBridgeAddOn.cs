using System;
using System.Windows;
using NinjaTrader.Gui;
using NinjaTrader.Gui.Tools;
using NinjaTrader.NinjaScript;
using NinjaTrader.NinjaScript.AddOns.Bridge;
using NinjaTrader.NinjaScript.AddOns.Bridge.Protocol;
using NinjaTrader.NinjaScript.AddOns.Bridge.Server;

namespace NinjaTrader.NinjaScript.AddOns
{
	public class NtBridgeAddOn : AddOnBase
	{
		private BridgeServer server;

		protected override void OnStateChange()
		{
			if (State == State.SetDefaults)
			{
				Name = "NtBridge";
				Description = "Read-only market-data bridge for the Python backend. No orders or accounts.";
			}
			else if (State == State.Terminated)
				BridgeGuard.Run("terminated", Stop);
		}

		protected override void OnWindowCreated(Window created)
		{
			if (!(created is ControlCenter))
				return;
			BridgeLog.Attach(message => Print(message));
			Start();
		}

		protected override void OnWindowDestroyed(Window destroyed)
		{
			if (destroyed is ControlCenter)
				BridgeGuard.Run("window destroyed", Stop);
		}

		private void Start()
		{
			BridgeGuard.Run("add-on start", () =>
			{
				if (server != null)
					return;
				BridgeConfig config = BridgeConfig.Load(NinjaTrader.Core.Globals.UserDataDir);
				BridgeLog.Info("config: " + config.Path);
				server = new BridgeServer(config);
				server.Start();
			});
		}

		private void Stop()
		{
			if (server == null)
				return;
			BridgeServer current = server;
			server = null;
			current.Stop();
		}
	}
}
