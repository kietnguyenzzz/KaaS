import pytest

from kaytiee.modules.content.prompts import (
    get_prompt_template,
    list_prompt_templates,
    render_prompt,
)
from kaytiee.modules.content.schemas import ContentLanguage


@pytest.mark.parametrize(
    "name",
    ["product_research", "hook_generation", "script_generation", "caption_generation"],
)
@pytest.mark.parametrize("lang", [ContentLanguage.VI, ContentLanguage.EN])
def test_all_prompt_templates_exist_and_are_versioned(name: str, lang: ContentLanguage):
    tpl = get_prompt_template(name, lang)
    assert tpl.name == name
    assert tpl.language is lang
    assert tpl.version in {"1.0.0", "1.1.0"}
    assert len(tpl.system_instruction) > 40
    assert "verified" in tpl.system_instruction.lower()


def test_list_prompt_templates_has_all_eight():
    templates = list_prompt_templates()
    assert len(templates) == 8


def test_render_prompt_substitutes_variables():
    tpl, text = render_prompt(
        "hook_generation",
        ContentLanguage.VI,
        product_name="Bàn phím cơ A75",
        summary="Tóm tắt sản phẩm",
        target_audience="Lập trình viên",
    )
    assert tpl.version == "1.0.0"
    assert "Bàn phím cơ A75" in text
    assert "{" not in text


def test_unknown_prompt_raises_key_error():
    with pytest.raises(KeyError):
        get_prompt_template("nonexistent", ContentLanguage.VI)
