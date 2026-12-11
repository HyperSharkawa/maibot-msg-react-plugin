import json
from typing import List, Tuple, Type, Optional

from src.common.logger import get_logger
from src.config.config import global_config
from src.plugin_system import (
    BasePlugin,
    register_plugin,
    BaseAction,
    ComponentInfo,
    ActionActivationType,
    ConfigField,
    database_api,
    llm_api,
    message_api
)

logger = get_logger("msg_react_plugin")
available_emojis = {}


class MessageReactAction(BaseAction):
    """处理消息反应的 Action"""
    action_name = "msg_react"
    action_description = (
        "向指定群聊消息“贴表情”（添加 reaction），表情会显示在对应消息的下面。"
        "这个动作不会发送消息内容，仅会有一个弱提示。"
        "msg_react action不视为回复消息,使用该动作不影响回复频率。你可以同时使用msg_react和任何其他动作。"
    )
    parallel_action = True
    activation_type = ActionActivationType.ALWAYS
    action_require = [
        "想对消息添加表情反应时",
        "想对某条消息做出轻量反应且不想reply或emoji时",
        "别人让你贴表情时",
        "注意: msg_react不应该作为emoji和reply的替代，请优先使用emoji和reply。",
    ]
    associated_types = ["text", "emoji"]
    action_parameters = {}

    emojis_string = ""

    async def execute(self) -> Tuple[bool, str]:
        """执行贴表情动作"""
        if not self.is_group:
            # 存储一个执行失败的动作信息
            await database_api.store_action_info(
                self.chat_stream,
                True,
                f"[贴表情消息: 贴表情失败，无法在私聊中贴表情]",
                False,
                self.thinking_id,
                self.action_data,
                self.action_name)
            return False, "只有群聊才能贴表情！"

        emoji_name, emoji_id = await self.select_emoji()
        if not emoji_name or not emoji_id:
            logger.error("选择的表情无法识别")
            return False, "选择的表情无法识别，贴表情失败！"

        # 发送贴表情命令
        payload = {"message_id": self.action_message.message_id, "emoji_id": emoji_id}
        display_message = f"[贴表情消息：贴在了消息“{self.action_message.processed_plain_text}”上，表情是={emoji_name}]"
        logger.debug(f"贴表情参数: {payload}")
        flag = await self.send_command("SET_MSG_EMOJI_LIKE", payload, display_message, True)

        # 存储动作信息
        await database_api.store_action_info(
            self.chat_stream,
            True,
            display_message,
            flag,
            self.thinking_id,
            self.action_data,
            self.action_name)
        return flag, f"贴表情成功: 贴在了消息“{self.action_message.processed_plain_text}”上，表情是={emoji_name}"

    async def select_emoji(self) -> Tuple[Optional[str], Optional[int]]:
        """使用LLM选择合适的表情"""
        # 获取可用模型配置
        models = llm_api.get_available_models()
        model_config = models.get("utils")
        if not model_config:
            logger.error("未找到可用的tool_use模型配置")
            return None, None

        # 使用message_api构建最近消息
        recent_messages = message_api.get_recent_messages(chat_id=self.chat_id, limit=15)
        messages_text = message_api.build_readable_messages_to_str(
            recent_messages,
            replace_bot_name=True,
            timestamp_mode="relative"
        )

        # 构建prompt
        select_emoji_prompt = self.get_config("msg_react_plugin.select_emoji_prompt", "")
        select_emoji_prompt = f"{select_emoji_prompt.strip()}\n" if select_emoji_prompt else ""
        bot_name = global_config.bot.nickname
        bot_nickname = f",也有人叫你{','.join(global_config.bot.alias_names)}" if global_config.bot.alias_names else ""
        name_block = f"你的名字是{bot_name}{bot_nickname}。"
        prompt = (
            f"{name_block}{global_config.personality.personality}\n"
            "你正在qq群里聊天，下面是群里正在聊的内容，其中包含聊天记录和聊天中的图片\n"
            f"其中标注 {bot_name}(你) 的发言是你自己的发言，请注意区分:\n\n"
            f"{messages_text}\n\n"
            f"你的想法是:{self.action_reasoning}\n"
            f"你决定对消息 “{self.action_message.processed_plain_text}” 贴一个表情。\n"
            f"请你从以下可用的表情中选择一个最合适的表情: {self.emojis_string}\n"
            f"{select_emoji_prompt}"
            "只需要返回表情的名称，不要进行任何解释或添加其他多余的文字。"
        )
        logger.debug(f"选择表情的LLM Prompt: {prompt}")

        # 调用LLM选择表情
        success, response, _, _ = await llm_api.generate_with_model(prompt, model_config=model_config)
        if not success:
            logger.error(f"选择表情失败: {response}")
            return None, None

        # 解析LLM响应
        selected_emoji = response.strip()
        emoji_id = available_emojis.get(selected_emoji, None)
        if not emoji_id:
            logger.warning(f"选择的表情无法识别: {selected_emoji}")
            return None, None
        return selected_emoji, emoji_id


# ===== 插件注册 =====

@register_plugin
class MessageReactPlugin(BasePlugin):
    """贴表情插件"""

    # 插件基本信息
    plugin_name: str = "msg_react_plugin"  # 内部标识符
    enable_plugin: bool = True
    dependencies: List[str] = []  # 插件依赖列表
    python_dependencies: List[str] = []  # Python包依赖列表
    config_file_name: str = "config.toml"  # 配置文件名

    # 配置节描述
    config_section_descriptions = {"msg_react_plugin": "消息贴表情配置"}

    # 配置Schema定义
    config_schema: dict = {
        "msg_react_plugin": {
            "action_require": ConfigField(type=str,
                                          input_type="textarea",
                                          default="\n".join(MessageReactAction.action_require),
                                          description="贴表情动作决策prompt"),
            "select_emoji_prompt": ConfigField(type=str,
                                        input_type="textarea",
                                        default="对逆天的消息可以选择“狂按按钮”表情",
                                        description="选择表情的prompt"),
            "available_emojis": ConfigField(type=list,
                                            item_type="object",
                                            item_fields={
                                                "name": {"type": "string", "label": "表情名称",
                                                            "placeholder": "表情名称，如: 大哭"},
                                                "id": {"type": "number",
                                                                "label": "表情ID",
                                                                "placeholder": "表情对应的ID，如: 5"}
                                            },
                                            default=[{'name': '大哭', 'id': 5}, {'name': '委屈', 'id': 9}, {'name': '骷髅头', 'id': 37}, {'name': '木槌敲头', 'id': 38}, {'name': '猪头', 'id': 46}, {'name': '抱抱', 'id': 49}, {'name': '便便', 'id': 59}, {'name': '玫瑰', 'id': 63}, {'name': '爱心', 'id': 66}, {'name': '点赞', 'id': 76}, {'name': 'OK', 'id': 124}, {'name': '礼花', 'id': 144}, {'name': '爆筋', 'id': 146}, {'name': '棒棒糖', 'id': 147}, {'name': '药丸', 'id': 168}, {'name': '卖萌', 'id': 175}, {'name': '鬼魂', 'id': 187}, {'name': '托腮', 'id': 212}, {'name': '辣眼睛', 'id': 265}, {'name': '狗头', 'id': 277}, {'name': '摸鱼', 'id': 285}, {'name': '喵喵', 'id': 307}, {'name': '打call', 'id': 311}, {'name': '菜狗', 'id': 317}, {'name': '大怨种', 'id': 344}, {'name': '贴贴', 'id': 350}, {'name': '头秃', 'id': 390}, {'name': '狂按按钮', 'id': 424}, {'name': '㊗️', 'id': 12951}],
                                            description="表情列表及其对应ID"),
        }
    }

    def get_plugin_components(self) -> List[Tuple[ComponentInfo, Type]]:
        raw_action_require: Optional[str]
        if raw_action_require := self.config.get("msg_react_plugin", {}).get("action_require"):
            MessageReactAction.action_require = raw_action_require.split("\n")
        if available_emojis_settings := self.config.get("msg_react_plugin", {}).get("available_emojis"):
            global available_emojis
            for emoji in available_emojis_settings:
                available_emojis[emoji['name']] = emoji['id']
            MessageReactAction.emojis_string = json.dumps(list(available_emojis.keys()), ensure_ascii=False)
        return [(MessageReactAction.get_action_info(), MessageReactAction)]
