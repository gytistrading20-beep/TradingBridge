import MetaTrader5 as mt5

if not mt5.initialize():
    print("initialize() failed, error code =",mt5.last_error())
    quit()

positions=mt5.positions_get()
if positions==None:
    print("No positions, error code={}".format(mt5.last_error()))
elif len(positions) > 0:
    for position in positions:
        print(f"[{position.ticket}] {position.symbol} {'BUY' if position.type == 0 else 'SELL'} {position.volume}")
else:
    print("Positions found: 0")

mt5.shutdown()
