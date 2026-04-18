import MetaTrader5 as mt5


class ReverseWorkflow:
    def opposite_type_for_action(self, action: str):
        if action == "buy":
            return mt5.ORDER_TYPE_SELL
        if action == "sell":
            return mt5.ORDER_TYPE_BUY
        return None

    def should_reverse(self, action: str, config_data: dict) -> bool:
        execution = config_data.get("execution", {})
        return action in {"buy", "sell"} and bool(execution.get("auto_reverse", True))
