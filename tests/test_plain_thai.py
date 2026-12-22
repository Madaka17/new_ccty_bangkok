"""Every prompt that writes Thai text for people carries the shared plain-wording rule; classifier/extraction prompts do not."""
from backend.agents import chat_route, chat_service, flood_agent, riskbkk_agent, traffy_agent
from backend.core import local_llm
from backend.water import bkk_districts, national_forecast, north_route, province_flood

RULE = local_llm.PLAIN_THAI.strip()


def test_plain_thai_in_module_level_prompts():
    prompts = [
        chat_service.SYSTEM_PROMPT,
        flood_agent.SYSTEM_PROMPT,
        riskbkk_agent.SYSTEM_PROMPT,
        traffy_agent.SYSTEM_PROMPT,
        province_flood.SYSTEM_PROMPT,
        north_route.PROMPT,
        bkk_districts.PROMPT,
    ]
    for p in prompts:
        assert RULE in p


def test_plain_thai_in_national_forecast_rules_reaches_all_four_prompts():
    assert RULE in national_forecast.RULES
    for p in (national_forecast.WATER_PROMPT, national_forecast.PROVINCE_PROMPT,
              national_forecast.ROAD_PROMPT, national_forecast.SUMMARY_PROMPT):
        assert RULE in p


def test_plain_thai_absent_from_trip_classifier():
    assert RULE not in chat_route.TRIP_PROMPT
