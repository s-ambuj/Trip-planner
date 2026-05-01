from __future__ import annotations

import json
import re
from typing import Any

from app.services.ai import ai_summarize


def dedupe_preserve_order(values: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        cleaned = value.strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            ordered.append(cleaned)
    return ordered


def clean_place_names(values: list[str], city: str) -> list[str]:
    cleaned: list[str] = []
    for value in values:
        text = re.sub(r"\s+", " ", str(value or "").strip())
        text = text.split("|")[0].split(" - ")[0].strip(" ,.-")
        text = text.encode("ascii", "ignore").decode("ascii").strip()
        if not text:
            continue
        if text.lower() == city.strip().lower():
            continue
        if text.lower() in {"option", "local stop", "attraction", "restaurant", "hotel"}:
            continue
        cleaned.append(text)
    return dedupe_preserve_order(cleaned)


def is_generic_place_name(name: str, city: str) -> bool:
    text = name.strip().lower()
    city_text = city.strip().lower()
    if not text or text == city_text:
        return True
    generic_words = (
        "temple", "temples", "beach", "market", "markets", "food", "local",
        "area", "areas", "spot", "spots", "experience", "district", "sightseeing",
        "attraction", "attractions", "place", "places", "museum", "park",
    )
    if city_text and text.startswith(f"{city_text} "):
        tail = text[len(city_text):].strip()
        return any(token in tail for token in generic_words)
    return any(token in text for token in generic_words) and len(text.split()) <= 4


def pick_unique_place(pool: list[str], used: set[str], fallback: str) -> str:
    for candidate in pool:
        key = candidate.lower()
        if key not in used:
            used.add(key)
            return candidate
    return fallback


def slot_text(slot: Any, city: str, slot_pool: list[str], used: set[str], fallback: str) -> dict[str, str]:
    if isinstance(slot, dict):
        place = str(slot.get("place") or slot.get("name") or slot.get("title") or "").strip()
        tip = str(slot.get("tip") or slot.get("try") or slot.get("note") or "").strip()
    else:
        place = str(slot or "").strip()
        tip = ""

    if not place or is_generic_place_name(place, city) or place.lower() in used:
        place = pick_unique_place(slot_pool, used, fallback)
    else:
        used.add(place.lower())
    return {"place": place, "tip": tip or "Check hours and transit time before leaving."}


async def generate_itinerary(
    city: str,
    attractions: list[dict[str, Any]],
    food: list[dict[str, Any]],
    areas: list[dict[str, Any]],
    interests: list[str],
    num_days: int,
) -> list[dict[str, Any]]:
    interest_str = ", ".join(interests) if interests else "general sightseeing"
    attraction_names = clean_place_names([a.get("name", "") for a in attractions if a.get("name")], city)
    food_names = clean_place_names([f.get("name", "") for f in food if f.get("name")], city)
    area_names = clean_place_names([a.get("name", "") for a in areas if a.get("name")], city)

    prompt = (
        f"City: {city}. Trip duration: {num_days} days. Traveller interests: {interest_str}.\n"
        f"Attractions: {json.dumps(attraction_names)}\n"
        f"Food spots: {json.dumps(food_names)}\n"
        f"Areas: {json.dumps(area_names)}\n"
        "Create a day-wise itinerary. Never repeat the same named place across days. "
        "Use only real names from the lists. Each day needs morning, afternoon, evening. "
        f"Return only a JSON array of {num_days} objects with day, theme, morning, afternoon, evening."
    )
    ai = await ai_summarize(prompt, max_tokens=900)
    if ai:
        try:
            parsed = json.loads(re.sub(r"```(?:json)?|```", "", ai).strip())
            if isinstance(parsed, list) and len(parsed) >= num_days:
                return sanitize_itinerary(parsed[:num_days], city, attraction_names, food_names, area_names)
        except Exception:
            pass
    return fallback_itinerary(city, attraction_names, food_names, area_names, num_days)


def sanitize_itinerary(
    parsed: list[Any],
    city: str,
    attraction_names: list[str],
    food_names: list[str],
    area_names: list[str],
) -> list[dict[str, Any]]:
    attractions_pool = dedupe_preserve_order(attraction_names)
    food_pool = dedupe_preserve_order(food_names)
    areas_pool = dedupe_preserve_order(area_names)
    used: set[str] = set()
    days: list[dict[str, Any]] = []
    for index, item in enumerate(parsed):
        item = item if isinstance(item, dict) else {}
        morning = slot_text(item.get("morning"), city, attractions_pool + areas_pool, used, f"{city} highlight {index + 1}")
        afternoon = slot_text(item.get("afternoon"), city, areas_pool + attractions_pool, used, f"{city} neighbourhood {index + 1}")
        evening = slot_text(item.get("evening"), city, food_pool + areas_pool, used, f"{city} dining {index + 1}")
        theme = str(item.get("theme") or item.get("title") or "").strip()
        if not theme or is_generic_place_name(theme, city):
            theme = f"{morning['place']} and {evening['place']}"
        days.append({"day": index + 1, "theme": theme, "morning": morning, "afternoon": afternoon, "evening": evening})
    return days


def fallback_itinerary(
    city: str,
    attraction_names: list[str],
    food_names: list[str],
    area_names: list[str],
    num_days: int,
) -> list[dict[str, Any]]:
    attractions = dedupe_preserve_order(attraction_names)
    food = dedupe_preserve_order(food_names)
    areas = dedupe_preserve_order(area_names)
    combined = dedupe_preserve_order(attractions + areas)
    if not combined and not food:
        return []
    days: list[dict[str, Any]] = []
    used: set[str] = set()
    for index in range(num_days):
        morning = pick_unique_place(attractions or combined, used, "")
        afternoon = pick_unique_place(combined, used, "")
        evening = pick_unique_place(food or areas, used, "")
        if not morning and not afternoon and not evening:
            continue
        days.append(
            {
                "day": index + 1,
                "theme": " and ".join(part for part in [morning, evening] if part) or f"{city} exploration",
                "morning": {"place": morning, "tip": "Start early and keep travel time low."},
                "afternoon": {"place": afternoon, "tip": "Pair this with nearby stops instead of crossing town."},
                "evening": {"place": evening, "tip": "Reserve ahead for popular dinner hours."},
            }
        )
    return days


async def generate_narrative_itinerary(
    city: str,
    hotel_name: str,
    attractions: list[dict[str, Any]],
    food: list[dict[str, Any]],
    areas: list[dict[str, Any]],
    interests: list[str],
    num_days: int,
) -> list[dict[str, Any]]:
    """Generate a narrative itinerary with multiple attractions and food recommendations per day."""
    
    attraction_names = clean_place_names([a.get("name", "") for a in attractions if a.get("name")], city)
    food_names = clean_place_names([f.get("name", "") for f in food if f.get("name")], city)
    area_names = clean_place_names([a.get("name", "") for a in areas if a.get("name")], city)
    
    # Build food recommendation map with "what to try"
    food_with_types = {}
    for f in food:
        name = f.get("name", "").strip()
        if name:
            food_type = f.get("type", "restaurant").lower()
            description = f.get("description", "").strip()
            food_with_types[name] = {
                "type": food_type,
                "description": description,
                "what_to_try": _get_food_recommendations(food_type, description)
            }
    
    # Ensure we have some data
    if not attraction_names and not area_names:
        return []
    
    # Use fallback activities list if attractions are limited
    fallback_activities = [
        "Explore local neighborhoods",
        "Visit popular shopping areas",
        "Experience street food and local markets",
        "Visit museums and cultural sites",
        "Enjoy outdoor activities and parks",
        "Relax at popular hangout spots",
        "Try local entertainment venues"
    ]
    
    # Create narrative itinerary with attractions and food
    narrative_days = []
    used_attractions: set[str] = set()
    used_food: set[str] = set()
    used_areas: set[str] = set()
    
    # Distribute items across days
    attractions_per_day = max(1, len(attraction_names) // max(1, num_days)) + 1
    
    for day_idx in range(num_days):
        day_num = day_idx + 1
        narrative_parts = []
        
        # Start from hotel
        narrative_parts.append(f"Start from {hotel_name}")
        
        # Pick 1-2 attractions/areas for this day
        day_attractions = []
        
        # First try to use real attractions
        for attr in attraction_names:
            if attr.lower() not in used_attractions and len(day_attractions) < 2:
                day_attractions.append(attr)
                used_attractions.add(attr.lower())
        
        # If we don't have enough attractions, add areas
        if len(day_attractions) < 1 and area_names:
            for area in area_names:
                if area.lower() not in used_areas:
                    day_attractions.append(f"explore {area}")
                    used_areas.add(area.lower())
                    break
        
        # If we still don't have content, use a generic activity
        if len(day_attractions) < 1:
            fallback_idx = day_idx % len(fallback_activities)
            day_attractions.append(fallback_activities[fallback_idx])
        
        # Add attractions to narrative
        for idx, attr in enumerate(day_attractions):
            if idx == 0 and not attr.startswith("explore") and not attr.startswith("Explore"):
                narrative_parts.append(f"Visit {attr}")
            elif idx == len(day_attractions) - 1 and not attr.startswith("explore") and not attr.startswith("Explore"):
                narrative_parts.append(f"Explore {attr}")
            else:
                narrative_parts.append(f"Then {attr}" if not attr.startswith("explore") else f"Then {attr}")
        
        # Pick lunch spot (for days before last day)
        lunch_spot = None
        if day_idx < num_days - 1:
            for food_name in food_names:
                if food_name.lower() not in used_food:
                    lunch_spot = food_name
                    used_food.add(food_name.lower())
                    break
            
            if lunch_spot:
                lunch_what = food_with_types.get(lunch_spot, {}).get("what_to_try", "Local specialties")
                narrative_parts.append(f"Lunch at {lunch_spot} (try {lunch_what})")
        
        # Pick dinner spot
        dinner_spot = None
        for food_name in food_names:
            if food_name.lower() not in used_food:
                dinner_spot = food_name
                used_food.add(food_name.lower())
                break
        
        if dinner_spot:
            dinner_what = food_with_types.get(dinner_spot, {}).get("what_to_try", "Local specialties")
            narrative_parts.append(f"Dinner at {dinner_spot} (try {dinner_what})")
        else:
            # If no specific food place, suggest dining in an area or at local spots
            narrative_parts.append(f"Dinner at local {city} restaurants (try regional cuisine)")
        
        # Build the full narrative
        narrative = " → ".join(narrative_parts)
        
        # Create theme from main attractions
        main_attr = day_attractions[0] if day_attractions else f"Day {day_num}"
        if main_attr.startswith("explore"):
            theme = main_attr.title()
        else:
            theme = f"{main_attr} & {day_attractions[1]}" if len(day_attractions) > 1 else main_attr
        
        narrative_days.append({
            "day": day_num,
            "theme": theme,
            "narrative": narrative,
            "attractions": day_attractions,
            "lunch": lunch_spot,
            "dinner": dinner_spot,
        })
    
    return narrative_days


def _get_food_recommendations(food_type: str, description: str) -> str:
    """Generate 'what to try' recommendations based on food type and description."""
    
    food_type_lower = food_type.lower()
    
    # Map food types to typical dishes
    recommendations = {
        "restaurant": "their signature dishes and local specialties",
        "cafe": "their specialty coffee and pastries",
        "bar": "their signature cocktails",
        "bakery": "fresh bread and local pastries",
        "street_food": "street food specialties and local snacks",
        "biryani": "authentic biryani with meat or vegetables",
        "curry": "regional curry specialties",
        "seafood": "fresh seafood of the day",
        "vegetarian": "creative vegetarian dishes",
        "dessert": "traditional desserts and sweets",
        "pizza": "thin-crust or wood-fired pizzas",
        "burger": "gourmet burgers with local toppings",
        "sushi": "nigiri and specialty rolls",
        "noodle": "hand-pulled or stir-fried noodle dishes",
        "brunch": "their eggs benedict or breakfast specials",
    }
    
    # Check if description or type matches
    for key, value in recommendations.items():
        if key in food_type_lower or key in description.lower():
            return value
    
    # Default recommendation
    if "vegetarian" in food_type_lower or "vegan" in description.lower():
        return "creative vegetarian or vegan options"
    elif "street" in food_type_lower:
        return "local street food specialties"
    else:
        return "their local specialties and house recommendations"
