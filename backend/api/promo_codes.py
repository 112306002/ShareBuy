"""
KOC 專屬優惠碼的格式：SB-<活動縮寫>-<KOC 推廣代號>-<2 碼隨機>，例如 SB-TEA-AMY-3X。
- SB 固定開頭，一看就知道是 ShareBuy 的碼
- 活動縮寫由廠商在建立活動時填（選填，沒填就省略），系統會從活動/商品名稱推薦
- KOC 推廣代號在個人資料設定；沒設的話用 3 碼隨機
- 隨機碼拿掉容易看錯的 0/O/1/I/L，碼一律大寫，結帳比對不分大小寫
舊格式（KOC00012-457）已經發出去的碼照常有效，只有新核准的任務用新格式。
"""
import re
import secrets

from pypinyin import Style, lazy_pinyin

CODE_BRAND = 'SB'
SAFE_ALPHABET = 'ABCDEFGHJKMNPQRSTUVWXYZ23456789'

PREFIX_MIN, PREFIX_MAX = 2, 6
HANDLE_MIN, HANDLE_MAX = 3, 10

# 不能拿來當縮寫/代號的字：平台自己的字、容易被誤會成官方的字、不雅字
RESERVED_WORDS = {
    'SB', 'SHAREBUY', 'ADMIN', 'OFFICIAL', 'STAFF', 'TEST', 'NULL', 'NONE', 'FREE',
    'KOC', 'VIP', 'GM', 'SYSTEM', 'SUPPORT',
}
BLOCKED_SUBSTRINGS = (
    'FUCK', 'SHIT', 'BITCH', 'DICK', 'PUSSY', 'CUNT', 'SEX', 'PORN', 'NAZI', 'KKK',
    'TMD', 'WTF', 'NMSL', 'CNM', 'DIAO',
)

# 活動縮寫推薦用的中英對照：名稱裡出現左邊的字就推薦右邊的縮寫。
# 長的詞放前面，避免「紅茶」先被「茶」吃掉後少了更精準的建議。
KEYWORD_PREFIXES = [
    # 飲品
    ('咖啡', 'COFFEE'), ('拿鐵', 'LATTE'), ('紅茶', 'TEA'), ('綠茶', 'TEA'), ('烏龍', 'OOLONG'),
    ('奶茶', 'BOBA'), ('茶包', 'TEA'), ('茶葉', 'TEA'), ('茶', 'TEA'), ('果汁', 'JUICE'),
    ('氣泡', 'SODA'), ('啤酒', 'BEER'), ('紅酒', 'WINE'), ('葡萄酒', 'WINE'), ('酒', 'WINE'),
    ('牛奶', 'MILK'), ('豆漿', 'SOY'), ('優格', 'YOGURT'), ('可可', 'COCOA'), ('水', 'WATER'),
    # 食品
    ('牛軋糖', 'NOUGAT'), ('巧克力', 'CHOCO'), ('餅乾', 'COOKIE'), ('蛋糕', 'CAKE'), ('鳳梨酥', 'CAKE'),
    ('麵包', 'BREAD'), ('吐司', 'TOAST'), ('果乾', 'FRUIT'), ('水果', 'FRUIT'), ('堅果', 'NUTS'),
    ('果醬', 'JAM'), ('蜂蜜', 'HONEY'), ('糖果', 'CANDY'), ('糖', 'CANDY'), ('零食', 'SNACK'),
    ('泡麵', 'NOODLE'), ('麵', 'NOODLE'), ('米', 'RICE'), ('醬', 'SAUCE'), ('油', 'OIL'),
    ('肉乾', 'JERKY'), ('牛肉', 'BEEF'), ('豬肉', 'PORK'), ('雞', 'MEAT'), ('海鮮', 'SEA'),
    ('魚', 'FISH'), ('蝦', 'SHRIMP'), ('蛋', 'EGG'), ('冰淇淋', 'ICE'), ('布丁', 'PUDDING'),
    ('月餅', 'MOON'), ('年菜', 'FEAST'), ('便當', 'BENTO'), ('料理包', 'MEAL'), ('湯', 'SOUP'),
    ('芒果', 'MANGO'), ('鳳梨', 'PINE'), ('草莓', 'BERRY'), ('葡萄', 'GRAPE'), ('檸檬', 'LEMON'),
    # 保健
    ('益生菌', 'PROBIO'), ('膠原蛋白', 'GLOW'), ('維他命', 'VITA'), ('維生素', 'VITA'),
    ('葉黃素', 'LUTEIN'), ('魚油', 'OMEGA'), ('酵素', 'ENZYME'), ('蛋白', 'FIT'), ('保健', 'CARE'),
    ('營養', 'NUTRI'), ('滴雞精', 'BOOST'), ('雞精', 'BOOST'),
    # 美妝保養
    ('玻尿酸', 'HYDRA'), ('精華', 'SERUM'), ('面膜', 'MASK'), ('乳液', 'LOTION'), ('乳霜', 'CREAM'),
    ('化妝水', 'TONER'), ('卸妝', 'CLEAN'), ('洗面', 'CLEAN'), ('防曬', 'SUN'),
    ('口紅', 'LIP'), ('唇膏', 'LIP'), ('眼影', 'EYE'), ('粉底', 'BASE'), ('彩妝', 'MAKEUP'),
    ('香水', 'SCENT'), ('香氛', 'SCENT'), ('精油', 'AROMA'), ('蠟燭', 'CANDLE'), ('保養', 'SKIN'),
    ('保濕', 'MOIST'), ('美白', 'BRIGHT'), ('身體乳', 'BODY'), ('沐浴', 'BATH'), ('洗髮', 'HAIR'),
    ('護髮', 'HAIR'), ('牙膏', 'TOOTH'), ('指甲', 'NAIL'), ('肥皂', 'SOAP'), ('手工皂', 'SOAP'),
    # 服飾配件
    ('衣', 'WEAR'), ('褲', 'PANTS'), ('裙', 'SKIRT'), ('鞋', 'SHOES'), ('襪', 'SOCKS'), ('帽', 'HAT'),
    ('包', 'BAG'), ('錢包', 'WALLET'), ('手錶', 'WATCH'), ('項鍊', 'JEWEL'), ('耳環', 'JEWEL'),
    ('戒指', 'RING'), ('飾品', 'JEWEL'), ('眼鏡', 'EYE'),
    # 生活用品
    ('毛巾', 'TOWEL'), ('枕頭', 'PILLOW'), ('床', 'BED'), ('杯', 'CUP'), ('瓶', 'BOTTLE'), ('鍋', 'POT'),
    ('碗', 'BOWL'), ('餐具', 'DINE'), ('收納', 'HOME'), ('清潔', 'CLEAN'), ('洗衣', 'WASH'),
    ('文具', 'PAPER'), ('筆記本', 'NOTE'), ('筆', 'PEN'), ('書', 'BOOK'), ('玩具', 'TOY'),
    ('寵物', 'PET'), ('貓', 'CAT'), ('狗', 'DOG'), ('嬰兒', 'BABY'), ('植物', 'PLANT'), ('花', 'FLOWER'),
    ('耳機', 'AUDIO'), ('喇叭', 'AUDIO'), ('手機', 'PHONE'), ('充電', 'CHARGE'), ('相機', 'CAMERA'),
    ('燈', 'LAMP'), ('風扇', 'FAN'), ('露營', 'CAMP'), ('運動', 'SPORT'), ('瑜珈', 'YOGA'),
    # 型態
    ('禮盒', 'GIFT'), ('禮物', 'GIFT'), ('組合', 'SET'), ('套組', 'SET'), ('限定', 'LTD'),
    ('手工', 'CRAFT'), ('有機', 'GREEN'), ('台灣', 'TW'),
]


def random_part(length):
    return ''.join(secrets.choice(SAFE_ALPHABET) for _ in range(length))


def _normalize(value):
    return re.sub(r'[^A-Za-z0-9]', '', str(value or '')).upper()


def _blocked(value):
    return value in RESERVED_WORDS or any(word in value for word in BLOCKED_SUBSTRINGS)


def clean_prefix(value):
    """活動縮寫：2–6 個英文字母。回傳 (縮寫, 錯誤訊息)；空字串代表不設。"""
    raw = str(value or '').strip()
    if not raw:
        return '', None
    if not re.fullmatch(r'[A-Za-z]+', raw):
        return None, '活動縮寫只能用英文字母'
    prefix = raw.upper()
    if not PREFIX_MIN <= len(prefix) <= PREFIX_MAX:
        return None, f'活動縮寫要 {PREFIX_MIN}–{PREFIX_MAX} 個英文字母'
    if _blocked(prefix):
        return None, '這個縮寫不能使用，請換一個'
    return prefix, None


def clean_handle(value):
    """KOC 推廣代號：3–10 個英文或數字。回傳 (代號, 錯誤訊息)；空字串代表不設。"""
    raw = str(value or '').strip()
    if not raw:
        return '', None
    if not re.fullmatch(r'[A-Za-z0-9]+', raw):
        return None, '推廣代號只能用英文或數字'
    handle = raw.upper()
    if not HANDLE_MIN <= len(handle) <= HANDLE_MAX:
        return None, f'推廣代號要 {HANDLE_MIN}–{HANDLE_MAX} 個英文或數字'
    if not re.search(r'[A-Z]', handle):
        return None, '推廣代號至少要有一個英文字母'
    if _blocked(handle):
        return None, '這個代號不能使用，請換一個'
    return handle, None


def _pinyin_prefix(name):
    letters = ''.join(
        p[0] for p in lazy_pinyin(name, style=Style.FIRST_LETTER, errors='ignore') if p
    )
    return _normalize(letters)[:PREFIX_MAX]


def suggest_prefixes(name, previous=(), limit=3):
    """
    活動縮寫推薦（不用 AI）：依序是名稱裡對到的商品關鍵字、廠商之前用過的縮寫、
    名稱的英文字、中文拼音字首。只回傳通過 clean_prefix 檢查的。
    """
    name = str(name or '')
    candidates = []
    for keyword, prefix in KEYWORD_PREFIXES:
        if keyword in name:
            candidates.append(prefix)
    candidates.extend(previous)
    # 名稱裡本來就有英文（品牌名等），例如「SONY 耳機」→ SONY
    candidates.extend(re.findall(r'[A-Za-z]{2,}', name))
    candidates.append(_pinyin_prefix(name))

    suggestions = []
    for candidate in candidates:
        # 太長的不硬切（SUNSCREEN 切成 SUNSCR 很怪），直接跳過；拼音字首已經先截好
        prefix, error = clean_prefix(_normalize(candidate))
        if prefix and not error and prefix not in suggestions:
            suggestions.append(prefix)
        if len(suggestions) >= limit:
            break
    return suggestions


def build_promotion_code(prefix='', handle=''):
    parts = [CODE_BRAND]
    if prefix:
        parts.append(prefix)
    parts.append(handle or random_part(3))
    parts.append(random_part(2))
    return '-'.join(parts)


def canonical_promotion_code(raw):
    """消費者輸入的碼不分大小寫、前後空白：換成資料庫裡那組碼本來的寫法，查不到就原樣回傳。"""
    code = str(raw or '').strip()
    if not code:
        return code
    from api.models import CouponNew

    stored = (
        CouponNew.objects
        .filter(promotion_code__iexact=code)
        .values_list('promotion_code', flat=True)
        .first()
    )
    return stored or code
