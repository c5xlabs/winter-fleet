"""One access key, one step token, and words that only resemble them."""

ACCESS_KEY = "wfk_" + "Ab3" * 16 + "Z"
STEP_TOKEN = "wfw_" + "x9Q" * 16 + "m"
LOOKALIKES = (
    ACCESS_KEY[:-1],
    STEP_TOKEN[:-1],
    ACCESS_KEY + "1",
    STEP_TOKEN + "1",
    "wfx_" + "a" * 49,
    "wfw-" + "a" * 49,
    "wfw_token",
)
