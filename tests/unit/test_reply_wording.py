"""Replies read as plain words, and Arabic chips by the store's Arabic names."""

from __future__ import annotations

from app.agents.chip_check import worded_in_their_language
from app.agents.reply import customer_response
from app.agents.tools.common import RespondArgs
from app.schemas.text_choice import TextReplyChoice
from app.taxonomy.attributes import AttributeFamily

from tests.unit.agents.fakes import agent_services

ATTRIBUTES = agent_services().attributes


def _arabic(family: AttributeFamily, value: str) -> str:
    name = ATTRIBUTES.arabic(family, value)
    assert name
    return name


def test_bold_never_reaches_the_customer() -> None:
    reply = RespondArgs(
        message="For your room, **the third** is my pick.",
        follow_up_question="Do you prefer **the third** or the first?",
        choices=(TextReplyChoice(label="The third", value="the third"),),
    )

    response = customer_response(reply)

    assert response.message == "For your room, the third is my pick."
    assert response.follow_up_question == "Do you prefer the third or the first?"


def test_an_arabic_style_chip_reads_by_the_stores_arabic_names() -> None:
    chips = (
        TextReplyChoice(label="مودرن مينيمال", value="Modern and Minimalist"),
        TextReplyChoice(label="Beige", value="Beige"),
    )

    worded = worded_in_their_language(chips, ATTRIBUTES, arabic=True)

    modern = _arabic(AttributeFamily.STYLE, "Modern")
    minimalist = _arabic(AttributeFamily.STYLE, "Minimalist")
    beige = _arabic(AttributeFamily.COLOR, "Beige")
    assert worded[0].label == worded[0].value == f"{modern} و{minimalist}"
    assert worded[1].label == worded[1].value == beige


def test_a_chip_naming_no_value_keeps_the_agents_words() -> None:
    chips = (
        TextReplyChoice(label="حضور أوضح", value="a bolder presence"),
        TextReplyChoice(label="الثالثة", value="the third"),
    )

    assert worded_in_their_language(chips, ATTRIBUTES, arabic=True) == chips


def test_english_chips_are_left_as_written() -> None:
    chips = (TextReplyChoice(label="Modern and classy", value="Modern and Classy"),)

    assert worded_in_their_language(chips, ATTRIBUTES, arabic=False) == chips
