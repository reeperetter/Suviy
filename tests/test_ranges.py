from modules.pdf_scan import ranges


class FakeSettings(dict):
    def value(self, k, d=None):
        return self.get(k, d)

    def setValue(self, k, v):
        self[k] = v


def test_remember_only_ranges_and_dedup():
    s = FakeSettings()
    ranges.remember(s, "192.168.2.0/24")
    ranges.remember(s, "192.168.2.10-80")
    ranges.remember(s, "192.168.2.0/24")                  # дубль піднімається вгору
    ranges.remember(s, "192.168.2.50")                    # одиночна адреса - не діапазон
    ranges.remember(s, "   ")
    assert ranges.load(s) == ["192.168.2.10-80", "192.168.2.0/24"]


def test_limit_keeps_newest():
    s = FakeSettings()
    for i in range(8):
        ranges.remember(s, f"10.0.{i}.0/24")
    assert ranges.load(s) == [f"10.0.{i}.0/24" for i in range(3, 8)]


def test_clear_and_reset_words():
    s = FakeSettings()
    ranges.remember(s, "10.1.0.0/24")
    ranges.clear(s)
    assert ranges.load(s) == []
    assert ranges.is_reset(" Скинути ") and ranges.is_reset("reset") and not ranges.is_reset("10.0.0.0/24")


def test_load_tolerates_string_and_garbage():
    assert ranges.load(FakeSettings({"scan/ranges": "10.0.0.0/24"})) == ["10.0.0.0/24"]
    assert ranges.load(FakeSettings({"scan/ranges": ["", "  "]})) == []
