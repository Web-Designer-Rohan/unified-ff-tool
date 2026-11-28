"""Central configuration for the unified Free Fire tool.

Everything a test needs to redirect (endpoints, timeout, delay) lives on
``Settings``. The protocol constants are copied from the legacy generator.
"""

from __future__ import annotations

from dataclasses import dataclass, field

APP_ID = 100067
CLIENT_TYPE = 2
SDK_VERSION = "2.0.0"
RELEASE_VERSION = "OB55"
TIMEOUT = 8.0
BATCH_DELAY = 0.5

HEX_KEY = "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3"
API_KEY = HEX_KEY.encode()
AES_KEY = bytes([89, 103, 38, 116, 99, 37, 68, 69, 117, 104, 54, 37, 90, 99, 94, 56])
AES_IV = bytes([54, 111, 121, 90, 68, 114, 50, 50, 69, 51, 121, 99, 104, 106, 77, 37])
GGRE_TOKEN = bytes.fromhex(
    "47475245010101006b0200008ed1eef0b8732739d0e3a17e6660d5ec5d31d9d7dd5b461085e403b4d942d4d3"
    "62cef18a7dbb4c27e5480e9ce49fec7a4e4eccbf8981e25013af12e9c2aacb9028c8239368ff7683e822684b"
    "b9b597e4c67973ca9104a9733f7fccdae9de785253e3246781bdfd6355e84637083ffe8536c61fc9aa00ccb1"
    "88ed4aac8d4a6976c09a0ef130fe6b78fb7a4fcfcc1aa5cb66c877079c663b874e8f6b728721e0f0c6706207"
    "684b71fe048216b660fad2c3a735c1176f820ab9ef190343eb88468365089641a5fb1de69ac6447e07b39ea6"
    "7d6d8ba2e65d601610902f83414cfee8d4f3e30440b6b248a40111aced9abb12800f4dfaabb47201c46b0793"
    "05a65b0f7af27a3fc40234c8b20d248e8abe2e3b3e721c203e001be1bcccb935076f56b78abd76f2e3a89a79"
    "22668dcacb3e20a8ac63de33ccef3c5976934fbba6bb95128cc5b7677cea4c4bd3957664aba3481ccb861773"
    "05aa6263ee0e13f468bbdba8ccd74fe8880e0711eecad62aefa61eb8c7085e80e033b39a0a07db2fd1a444cd"
    "9cb88008baa2f827cac1a331a06e7b40d098436ee7ab47a1b9387db295123a9472c9c3ba2922bd50811f6183"
    "330e955e938f67e6a899d18dea5905f7f4f5ce644c87a2347cde6b5092d0be2a3e65a774652d350289f1135e"
    "825642e194572b62e27e2931408c08b3c7f7fd3d31eff7c9dcc8beac4fe6675188992eb31944acf5cbbeaee3"
    "6d293a2cdde1c397f9c0766aa73104218f4fea20608155f5ac761ff9940e13e4a1543856bd1246407e1f837d"
    "f0473fe95d6333faa2aecf2ac5498222a082a0420d334e7f337525b20837726dd0b386ea85f0d4ae3bc552ff"
    "9b95579fc6bad84c52abef920cb684467edf6eb41285198395860233c89b6bbf709cb3a8bdec7b77a4ac5b4d"
    "9f27acfed16c4690c53a1c"
)

REGIONS = {
    "IND": "India",
    "BD": "Bangladesh",
    "PK": "Pakistan",
    "ID": "Indonesia",
    "VN": "Vietnam",
    "TH": "Thailand",
    "BR": "Brazil",
    "ME": "Middle East",
    "CIS": "Russia / CIS",
    "SAC": "South America",
    "TW": "Taiwan",
}
REGION_CHOICES = {
    "1": "IND",
    "2": "BD",
    "3": "PK",
    "4": "ID",
    "5": "VN",
    "6": "TH",
    "7": "BR",
    "8": "ME",
    "9": "CIS",
    "10": "SAC",
    "11": "TW",
}

GUEST_REGISTER_URL = "https://100067.connect.garena.com/api/v2/oauth/guest:register"
TOKEN_GRANT_URL = "https://ffmconnect.live.gop.garenanow.com/api/v2/oauth/guest/token:grant"
TOKEN_GRANT_FALLBACK_URL = "https://100067.connect.garena.com/oauth/guest/token/grant"
MAJOR_REGISTER_URL = "https://loginbp.ppmainecoonghj.com/MajorRegister"
MAJOR_LOGIN_URL = "https://loginbp.ppmainecoonghj.com/MajorLogin"


def resolve_region(value):
    """Return the canonical region code, accepting ``IND`` or a legacy ``1``-``11`` choice."""
    key = str(value).strip().upper()
    if key in REGIONS:
        return key
    if key in REGION_CHOICES:
        return REGION_CHOICES[key]
    raise ValueError(f"Unknown region: {value!r}")


@dataclass
class Settings:
    guest_register_url: str = GUEST_REGISTER_URL
    token_grant_url: str = TOKEN_GRANT_URL
    token_grant_fallback_url: str = TOKEN_GRANT_FALLBACK_URL
    major_register_url: str = MAJOR_REGISTER_URL
    major_login_url: str = MAJOR_LOGIN_URL
    api_key: bytes = API_KEY
    aes_key: bytes = AES_KEY
    aes_iv: bytes = AES_IV
    ggre_token: bytes = GGRE_TOKEN
    timeout: float = TIMEOUT
    batch_delay: float = BATCH_DELAY
    release_version: str = RELEASE_VERSION
    app_id: int = APP_ID
    client_type: int = CLIENT_TYPE
    sdk_version: str = SDK_VERSION
    regions: dict = field(default_factory=lambda: dict(REGIONS))


DEFAULT_SETTINGS = Settings()
