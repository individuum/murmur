import pytest

import netguard


@pytest.mark.parametrize("address", [
    "127.0.0.1", "10.0.0.5", "172.16.4.1", "172.31.255.254", "192.168.178.20",
    "169.254.10.10", "::1", "fd12:3456:789a::1", "fe80::1%eth0", "::ffff:192.168.1.5",
])
def test_private_addresses(address):
    assert netguard.is_private_address(address)


@pytest.mark.parametrize("address", [
    "8.8.8.8", "172.32.0.1", "192.169.1.1", "100.64.0.1", "0.0.0.0", "224.0.0.1",
    "2001:4860:4860::8888", "::ffff:8.8.8.8", "not-an-ip", "",
])
def test_public_or_invalid_addresses(address):
    assert not netguard.is_private_address(address)


def test_host_with_only_private_addresses_passes():
    netguard.check("praxis-server", resolver=lambda h: ["192.168.1.10", "fd00::10"])


def test_one_public_address_is_enough_to_refuse():
    with pytest.raises(netguard.NotLocalError) as err:
        netguard.check("mixed.example", resolver=lambda h: ["192.168.1.10", "93.184.216.34"])
    assert "93.184.216.34" in str(err.value)
    assert "Nothing was sent" in str(err.value)


def test_unresolvable_host_is_refused():
    def boom(host):
        raise OSError("no such host")
    with pytest.raises(netguard.NotLocalError):
        netguard.check("gibtesnicht.invalid", resolver=boom)


def test_empty_host_and_empty_answer_are_refused():
    assert netguard.why_not_local("") is not None
    assert netguard.why_not_local("x", resolver=lambda h: []) is not None


def test_literal_addresses_and_brackets():
    assert netguard.why_not_local("127.0.0.1") is None
    assert netguard.why_not_local("[::1]") is None
    assert netguard.why_not_local("1.1.1.1") is not None


def test_cache_is_used_for_the_system_resolver(monkeypatch):
    netguard.clear_cache()
    calls = []

    def fake(host):
        calls.append(host)
        return ["10.0.0.1"]

    monkeypatch.setattr(netguard, "_system_resolver", fake)
    netguard.check("srv")
    netguard.check("srv")
    assert calls == ["srv"]
    netguard.clear_cache()
