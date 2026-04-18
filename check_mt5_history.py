import MetaTrader5 as mt5
from datetime import datetime

if not mt5.initialize():
    print("initialize() failed, error code =",mt5.last_error())
    quit()

from_date=datetime(2026, 4, 15)
to_date=datetime.now()

deals=mt5.history_deals_get(from_date, to_date)
if deals==None:
    print("No deals, error code={}".format(mt5.last_error()))
elif len(deals) > 0:
    for deal in deals[-10:]:
        print(f"[{deal.time}] {deal.symbol} {deal.type} {deal.volume} at {deal.price} / reason: {deal.reason}")
else:
    print("Deals found: 0")

mt5.shutdown()
