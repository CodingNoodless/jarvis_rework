from scripts.bench.config import TEMPLATES_DIR, load_config


def test_every_configured_chat_template_exists() -> None:
    for m in load_config().llm:
        if m.chat_template is not None:
            assert (TEMPLATES_DIR / m.chat_template).is_file(), m.id
            assert m.template_args()[0] == "--chat-template-file"
        else:
            assert m.template_args() == ()
