import re


class SymbolMapper:
    def _normalize_key(self, value: str) -> str:
        return re.sub(r"[^A-Z0-9]+", "", str(value or "").upper())

    def parse(self, config_data: dict) -> dict[str, str]:
        integrations = config_data.get("integrations", {})
        symbol_map = {}

        direct_map = integrations.get("symbol_map", {})
        if isinstance(direct_map, dict):
            for source, target in direct_map.items():
                source_text = str(source or "").strip()
                target_text = str(target or "").strip()
                if source_text and target_text:
                    symbol_map[source_text.upper()] = target_text
                    symbol_map[self._normalize_key(source_text)] = target_text

        mapping_text = str(integrations.get("symbol_mapping_text", "") or "")
        for raw_line in mapping_text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            if "=>" in line:
                source, target = line.split("=>", 1)
            elif "=" in line:
                source, target = line.split("=", 1)
            elif "," in line:
                source, target = line.split(",", 1)
            else:
                continue

            source_text = source.strip()
            target_text = target.strip()
            if not source_text or not target_text:
                continue

            symbol_map[source_text.upper()] = target_text
            symbol_map[self._normalize_key(source_text)] = target_text

        return symbol_map

    def apply(self, symbol: str, config_data: dict) -> str:
        if not symbol:
            return symbol

        symbol_map = self.parse(config_data)
        return symbol_map.get(symbol.upper()) or symbol_map.get(self._normalize_key(symbol)) or symbol
