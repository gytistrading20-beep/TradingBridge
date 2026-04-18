import MetaTrader5 as mt5

if not mt5.initialize():
    print("Failed to initialize MT5")
    quit()

symbols = mt5.symbols_get()
if symbols:
    matches = [s.name for s in symbols if "XAU" in s.name.upper() or "GOLD" in s.name.upper()]
    print(f"Found {len(matches)} symbols matching XAU/GOLD: {matches}")
    
    for name in matches[:5]:
        info = mt5.symbol_info(name)
        tick = mt5.symbol_info_tick(name)
        selected = mt5.symbol_select(name, True)
        tick_after = mt5.symbol_info_tick(name)
        print(f"Symbol: {name}")
        print(f"  Selected: {selected}")
        print(f"  Tick (before select): {tick}")
        print(f"  Tick (after select): {tick_after}")

mt5.shutdown()
