"""Every tool the agents may call, assembled once into the registry."""

from __future__ import annotations

from app.agents.tools.calculate import calculate_tool
from app.agents.tools.cheaper_budget import ask_cheaper_budget_tool
from app.agents.tools.common import HAND_BACK, RESPOND
from app.agents.tools.design import design_tools
from app.agents.tools.different_options import what_could_change_tool
from app.agents.tools.fit_form import ask_fit_form_tool
from app.agents.tools.floor_plan import floor_plan_tools
from app.agents.tools.goals import update_goal_tool
from app.agents.tools.notes import note_about_them_tool
from app.agents.tools.orders import order_tools
from app.agents.tools.pick_rooms import pick_room_tool
from app.agents.tools.product_form import ask_product_form_tool
from app.agents.tools.registry import ToolRegistry
from app.agents.tools.room_form import ask_room_form_tool
from app.agents.tools.room_notes import note_room_tool, use_room_from_before_tool
from app.agents.tools.sales import sales_tools
from app.agents.tools.schemas import ToolSchemas
from app.agents.tools.shelf import shelf_tool
from app.agents.tools.shopping import shopping_tools
from app.agents.tools.signals import note_signal_tool
from app.agents.tools.support import support_tools
from app.agents.tools.taste import forget_me_tool, remember_taste_tool


def build_registry(schemas: ToolSchemas) -> ToolRegistry:
    return ToolRegistry(
        [
            *shopping_tools(schemas),
            what_could_change_tool(schemas),
            ask_cheaper_budget_tool(schemas),
            *design_tools(schemas),
            *floor_plan_tools(schemas),
            *sales_tools(schemas),
            *support_tools(schemas),
            *order_tools(schemas),
            shelf_tool(schemas),
            remember_taste_tool(schemas),
            forget_me_tool(),
            note_about_them_tool(),
            note_signal_tool(),
            update_goal_tool(schemas),
            note_room_tool(schemas),
            use_room_from_before_tool(),
            ask_room_form_tool(schemas),
            ask_product_form_tool(schemas),
            ask_fit_form_tool(),
            pick_room_tool(),
            calculate_tool(),
            RESPOND,
            HAND_BACK,
        ]
    )
