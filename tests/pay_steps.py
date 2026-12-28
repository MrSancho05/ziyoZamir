"""Kirim / xarid kartasi bosqichlari (test yordamchisi)."""
from app.keyboards.callbacks import AiPayCb


def pay_taps(draft_id: str, paid: str = "") -> list:
    """callback_data ketma-ketligi: 💳 Qarzga -> Асил; paid="naqd"|"karta" -> ✅ To'langan -> usul -> З-З-М."""
    if not paid:
        steps = [("credit", 0), ("debtor", 0)]
    else:
        steps = [("paid", 0), ("method", 0 if paid == "karta" else 1), ("payer", 0)]
    return [AiPayCb(a=a, d=str(draft_id), i=i).pack() for a, i in steps]
