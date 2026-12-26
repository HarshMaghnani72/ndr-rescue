import base64
import hashlib
import hmac

from app.channels import TwilioChannel, e164, whatsapp_address
from app.settings import load_settings
from app.store import Store


class FakeTwilio(TwilioChannel):
    def __init__(self, settings, store):
        super().__init__(settings, store)
        self.sent = []

    @property
    def whatsapp_enabled(self):
        return True

    async def send_whatsapp(self, to, body):
        self.sent.append((to, body))
        return "SM-test"


def test_phone_normalization_and_signature():
    assert e164("9876543210") == "+919876543210"
    assert whatsapp_address("+919876543210") == "whatsapp:+919876543210"
    settings = load_settings(db_path=":memory:", twilio_auth_token="secret")
    channel = TwilioChannel(settings, Store(":memory:"))
    params = {"Body": "hello", "MessageSid": "SM1"}
    raw = "https://example.test/api/webhooks/twilio/whatsapp" + "".join(k + params[k] for k in sorted(params))
    signature = base64.b64encode(hmac.new(b"secret", raw.encode(), hashlib.sha1).digest()).decode()
    assert channel.valid_signature("https://example.test/api/webhooks/twilio/whatsapp", params, signature)


async def test_outbound_messages_are_delivered_once():
    settings = load_settings(db_path=":memory:", twilio_auth_token="secret")
    store = Store(":memory:")
    channel = FakeTwilio(settings, store)
    conv = store.create_conversation(
        awb="A", ndr_id="N", tenant="T", phone="9876543210", channel="whatsapp",
        status="open", state="open", slots={}, brand="B", reason="CUSTOMER_NOT_REACHABLE",
    )
    store.add_message(conv["id"], "out", "bot", "Hello")
    assert await channel.deliver_pending(conv) == 1
    assert await channel.deliver_pending(conv) == 0
    assert channel.sent == [("9876543210", "Hello")]
