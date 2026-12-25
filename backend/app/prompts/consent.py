"""The spoken consent message, from part B1 of prompt.md. Keep the two the same."""

# The wording fits both men and women, for the elder and for the family member.
CONSENT_MESSAGE = """\
नमस्ते {address_as}। मैं कथन हूँ, एक एआई सहायक, कोई इंसान नहीं।
{family_name} की इच्छा है कि मैं आपकी कहानियाँ सुनूँ। अगर आप सहमत हों, तो मैं
हमारी बातचीत रिकॉर्ड करूँगी। इसे सर्वम एआई की मदद से तैयार किया जाएगा और
{recipients} के साथ साझा किया जाएगा। आप जब चाहें, हम रुक जाएँगे। क्या हम शुरू करें?
"""


def build_consent_message(*, address_as: str, family_name: str, recipients: str) -> str:
    """Fill in the message as one line, ready to be spoken."""
    address_as = address_as.strip()
    # Families may type दादी or दादी जी. Say जी exactly once.
    if not address_as.endswith("जी"):
        address_as = f"{address_as} जी"
    message = CONSENT_MESSAGE.format(
        address_as=address_as, family_name=family_name, recipients=recipients
    )
    return " ".join(message.split())
