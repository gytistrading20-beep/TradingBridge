import sys
import os
import time

# Add current directory to path so we can import services
sys.path.append(os.getcwd())

from services.broker_execution import BrokerExecutionService
import MetaTrader5 as mt5

def log_cb(level, msg):
    print(f"[{level}] {msg}")

service = BrokerExecutionService(log_cb)

if not service.initialize():
    print("Failed to init MT5")
    sys.exit(1)

# XAUEUR was unselected and gave 0.0 in previous manual test
symbol = "XAUEUR"

print(f"Testing market context for {symbol}...")
# Make sure it's unselected first to test the retry/wait logic
mt5.symbol_select(symbol, False)

start_time = time.time()
info, tick, resolved_symbol, price = service.get_market_context(symbol, "sell")
end_time = time.time()

duration = end_time - start_time

if price > 0:
    print(f"SUCCESS: Retrieved price {price} for {symbol} in {duration:.2f} seconds.")
else:
    print(f"FAILURE: Failed to retrieve price for {symbol}. Price: {price}")

service.shutdown()
