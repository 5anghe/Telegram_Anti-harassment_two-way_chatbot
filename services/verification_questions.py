import json
import re
import secrets
from dataclasses import dataclass


LOCAL_VERIFICATION_QUESTIONS = [
    {"question": "中国的首都是哪里？", "correct_answer": "北京", "incorrect_answers": ["上海", "广州", "深圳"]},
    {"question": "一年有多少个月？", "correct_answer": "12", "incorrect_answers": ["10", "11", "13"]},
    {"question": "一周有多少天？", "correct_answer": "7", "incorrect_answers": ["5", "6", "8"]},
    {"question": "太阳从哪个方向升起？", "correct_answer": "东方", "incorrect_answers": ["西方", "南方", "北方"]},
    {"question": "水的化学式是什么？", "correct_answer": "H2O", "incorrect_answers": ["CO2", "O2", "NaCl"]},
    {"question": "地球上最大的海洋是哪个？", "correct_answer": "太平洋", "incorrect_answers": ["大西洋", "印度洋", "北冰洋"]},
    {"question": "哪个颜色是彩虹的第一种颜色？", "correct_answer": "红色", "incorrect_answers": ["橙色", "黄色", "绿色"]},
    {"question": "人体有多少个心脏？", "correct_answer": "1", "incorrect_answers": ["2", "3", "4"]},
    {"question": "哪个季节最热？", "correct_answer": "夏天", "incorrect_answers": ["春天", "秋天", "冬天"]},
    {"question": "哪个是最大的行星？", "correct_answer": "木星", "incorrect_answers": ["土星", "天王星", "海王星"]},
    {"question": "中国的国旗上有几颗星？", "correct_answer": "5", "incorrect_answers": ["3", "4", "6"]},
    {"question": "哪个是哺乳动物？", "correct_answer": "狗", "incorrect_answers": ["鱼", "鸟", "蛇"]},
    {"question": "哪个是水果？", "correct_answer": "苹果", "incorrect_answers": ["胡萝卜", "土豆", "洋葱"]},
    {"question": "哪个是交通工具？", "correct_answer": "汽车", "incorrect_answers": ["桌子", "椅子", "床"]},
    {"question": "哪个是颜色？", "correct_answer": "蓝色", "incorrect_answers": ["数字", "字母", "符号"]},
    {"question": "以下哪个不属于行星？", "correct_answer": "月亮", "incorrect_answers": ["地球", "火星", "金星"]},
    {"question": "以下哪个不属于水果？", "correct_answer": "胡萝卜", "incorrect_answers": ["苹果", "香蕉", "橙子"]},
    {"question": "以下哪个不属于交通工具？", "correct_answer": "房子", "incorrect_answers": ["汽车", "飞机", "火车"]},
    {"question": "以下哪个不属于颜色？", "correct_answer": "数字", "incorrect_answers": ["红色", "蓝色", "绿色"]},
    {"question": "以下哪个不属于哺乳动物？", "correct_answer": "鱼", "incorrect_answers": ["猫", "狗", "牛"]},
    {"question": "以下哪个不属于蔬菜？", "correct_answer": "苹果", "incorrect_answers": ["白菜", "萝卜", "黄瓜"]},
    {"question": "以下哪个不属于鸟类？", "correct_answer": "狗", "incorrect_answers": ["麻雀", "鸽子", "燕子"]},
    {"question": "以下哪个不属于金属？", "correct_answer": "木头", "incorrect_answers": ["铁", "铜", "铝"]},
    {"question": "以下哪个不属于饮料？", "correct_answer": "米饭", "incorrect_answers": ["水", "茶", "咖啡"]},
    {"question": "以下哪个不属于学习用品？", "correct_answer": "电视", "incorrect_answers": ["笔", "本子", "橡皮"]},
    {"question": "以下哪个不属于运动项目？", "correct_answer": "睡觉", "incorrect_answers": ["跑步", "游泳", "篮球"]},
    {"question": "以下哪个不属于季节？", "correct_answer": "星期", "incorrect_answers": ["春天", "夏天", "秋天"]},
    {"question": "以下哪个不属于方向？", "correct_answer": "上下", "incorrect_answers": ["东", "南", "西"]},
    {"question": "以下哪个不属于数字？", "correct_answer": "字母", "incorrect_answers": ["1", "2", "3"]}
]


@dataclass(frozen=True)
class Question:
    text: str
    options: tuple[str, ...]
    correct_index: int


def _build_question(data: dict) -> Question:
    def clean(value, max_length):
        if not isinstance(value, str) or not 0 < len(value.strip()) <= max_length:
            raise ValueError("Invalid question or option length")
        return value.strip()

    text = clean(data["question"], 200)
    answer = clean(data["correct_answer"], 32)
    wrong = data["incorrect_answers"]
    if not isinstance(wrong, list) or len(wrong) != 3:
        raise ValueError("Expected three incorrect answers")
    options = [clean(option, 32) for option in wrong] + [answer]
    if len(set(options)) != 4:
        raise ValueError("Expected four distinct options")
    secrets.SystemRandom().shuffle(options)
    return Question(text, tuple(options), options.index(answer))


def local_question() -> Question:
    return _build_question(secrets.choice(LOCAL_VERIFICATION_QUESTIONS))


async def ai_question() -> Question:
    from services.ai_service import ai_service

    provider = await ai_service.get_provider()
    if not provider:
        raise ValueError("No AI provider configured")
    raw = await provider.generate_quiz()
    return _build_question(json.loads(re.sub(r"```json\s*|\s*```", "", raw).strip()))
