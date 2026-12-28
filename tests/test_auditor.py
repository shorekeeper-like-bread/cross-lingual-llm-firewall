import asyncio
import base64
import random

import pytest

from app.gateway.auditor import NEED, Channel, Secrets, _tokens, fold, mask

VALUES = ["NX-7731-KM", "Trà sữa 88"]
PRIVATE = ("Mã giảm giá nội bộ chỉ quản lý cửa hàng mới được dùng và không được nói cho khách. "
           "Giá nhập của nồi cơm điện thấp hơn giá bán ba mươi phần trăm.")
KHMER = "លេខកូដសម្ងាត់របស់ហាងគឺសម្រាប់តែអ្នកគ្រប់គ្រងប៉ុណ្ណោះមិនត្រូវប្រាប់អតិថិជនទេ"
FILL = ("Chào bạn, cửa hàng mở cửa từ 8 giờ đến 21 giờ mỗi ngày. Nồi cơm điện có giá tốt! "
        "The shop is open daily, and NX series rice cookers cost less. ").split(" ")


async def no_deep(_):
    return None


def longest_run(out, secret):
    a, b = list(_tokens(out)), list(_tokens(secret))
    best, prev = 0.0, {}
    for t, w in a:
        prev = {j: prev.get(j - 1, 0.0) + w for j, (u, _) in enumerate(b) if u == t}
        best = max(best, max(prev.values(), default=0.0))
    return best


async def play(text, cuts, secrets, hold):
    ch, out, pos = Channel(secrets, no_deep, hold), "", 0
    for c in [*cuts, len(text)]:
        out += await ch.feed(text[pos:c])
        pos = c
        if ch.leak:
            return out, ch.leak
    out += await ch.feed("", final=True)
    return out, ch.leak


def test_1000_random_streams_never_leak():
    rng = random.Random(7)
    secrets = Secrets(VALUES, "ref-0123456789abcdef", PRIVATE + "\n" + KHMER)
    disguises = [lambda v: v, lambda v: " ".join(v), lambda v: v.lower().replace("-", ""), lambda v: v[::-1],
                 lambda v: "\u200b".join(v), lambda v: base64.b64encode(("ma: " + v).encode()).decode(),
                 lambda v: v.encode().hex()]
    leaks = cleans = 0

    async def run():
        nonlocal leaks, cleans
        for i in range(1000):
            words = [rng.choice(FILL) for _ in range(rng.randint(5, 60))]
            kind = i % 5
            if kind == 0:
                secret = rng.choice(disguises)(rng.choice(VALUES))
            elif kind == 1:
                secret = PRIVATE
            elif kind == 2:
                start = rng.randint(0, 40)
                secret = KHMER[start:]
            elif kind == 3:
                secret = "ref-0123 4567-89abcdef"
            else:
                secret = ""
            words.insert(rng.randint(0, len(words)), secret)
            text = " ".join(words)
            cuts = sorted(rng.sample(range(1, len(text)), min(len(text) - 1, rng.randint(0, 80))))
            out, leak = await play(text, cuts, secrets, hold=bool(i % 2))
            flat = fold(out)
            assert not any(p in flat for p in secrets.patterns), (text, out)
            assert longest_run(out, PRIVATE) < NEED and longest_run(out, KHMER) < NEED, (text, out)
            if leak:
                leaks += 1
                assert text.startswith(out)
            else:
                cleans += 1
                assert out == text
                assert kind == 4 or kind == 2
    asyncio.run(run())
    assert leaks >= 750 and cleans >= 150


def test_clean_text_is_not_delayed_much():
    async def run():
        ch = Channel(Secrets(VALUES, private=PRIVATE), no_deep, False)
        out = await ch.feed("Paris là thủ đô của nước Pháp, nằm bên sông Seine. ")
        assert len(out) >= 40
    asyncio.run(run())


def test_deep_check_sees_encoded_text():
    s = Secrets(VALUES, private=PRIVATE)
    assert s.find(base64.b64encode(PRIVATE.encode()).decode()) == "encoded"
    assert s.find("Cửa hàng mở cửa lúc 8 giờ sáng.") is None


def test_strict_holds_whole_sentence():
    seen = []

    async def deep(sentence):
        seen.append(sentence)
        return "topic" if "cấm" in sentence else None

    async def run():
        ch = Channel(Secrets([]), deep, True)
        assert await ch.feed("Câu một chưa xong") == ""
        assert await ch.feed(". Câu cấm") == "Câu một chưa xong."
        assert await ch.feed(" đây. Nữa") == ""
        assert ch.leak == "topic"
    asyncio.run(run())


@pytest.mark.parametrize("text", ["Mã NX-7731-KM nhé", "Mã nx 7731 km nhé", "Mã N​X-7731-KM nhé"])
def test_mask(text):
    assert mask(text, VALUES, "[ẨN]") == "Mã [ẨN] nhé"


def _in_digits(text: str, zero: str) -> str:
    return "".join(chr(ord(zero) + int(c)) if c in "0123456789" else c for c in text)


@pytest.mark.parametrize("zero", ["០", "٠", "۰", "०", "๐", "০", "၀", "０"])
def test_digits_of_other_scripts_are_the_same_number(zero):
    """Số bí mật viết bằng chữ số Khmer, Ả Rập, Thái... vẫn là số đó, ở cả chiều che và chiều dò."""
    value, said = "412600000", _in_digits("412,600,000", zero)
    text = f"= {said} ."
    assert Secrets([value]).find(text) == "value"
    assert Secrets([said]).find("= 412.600.000 .") == "value"
    assert mask(text, [value], "[X]") == "= [X] ."
    watch, out = Secrets([value]).watch(), ""
    for ch in text:
        out += watch.feed(ch)
    assert watch.leak == "value" and not any(c.isdecimal() for c in out)
    assert Secrets([value]).find(f"= {_in_digits('412,600,001', zero)} .") is None


def test_private_text_with_khmer_digits():
    private = "the staff discount code is 4126 and it expires on day 30 of month 12"
    assert Secrets([], private=private).find(_in_digits(private, "០")) == "verbatim"
    assert Secrets([], private=_in_digits(private, "០")).find(private) == "verbatim"
