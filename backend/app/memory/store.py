from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.core.config import get_settings


class MemoryStore:
    def __init__(self) -> None:
        self.settings = get_settings()
        self._mongo_collection = None
        self._chroma_collection = None
        self._fallback_trips: dict[str, dict[str, Any]] = {}
        self._connect()

    def _connect(self) -> None:
        try:
            from pymongo import MongoClient

            client = MongoClient(self.settings.mongodb_uri, serverSelectionTimeoutMS=700)
            client.admin.command("ping")
            self._mongo_collection = client[self.settings.mongo_db_name]["trips"]
        except Exception:
            self._mongo_collection = None

        try:
            import chromadb

            chroma = chromadb.PersistentClient(path=self.settings.chroma_path)
            self._chroma_collection = chroma.get_or_create_collection("trip_preferences")
        except Exception:
            self._chroma_collection = None

    @property
    def service_status(self) -> dict[str, str]:
        return {
            "mongodb": "connected" if self._mongo_collection is not None else "fallback-memory",
            "chroma": "connected" if self._chroma_collection is not None else "fallback-memory",
        }

    async def retrieve_preferences(self, user_id: str, query: str) -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        if self._mongo_collection is not None:
            docs = self._mongo_collection.find({"request.user_id": user_id}).sort("created_at", -1).limit(3)
            matches.extend(
                {"source": "mongodb", "destination": doc.get("request", {}).get("destination"), "summary": doc.get("summary")}
                for doc in docs
            )
        else:
            matches.extend(
                {"source": "fallback-memory", "destination": trip.get("request", {}).get("destination"), "summary": trip.get("summary")}
                for trip in list(self._fallback_trips.values())[-3:]
                if trip.get("request", {}).get("user_id") == user_id
            )

        if self._chroma_collection is not None:
            try:
                result = self._chroma_collection.query(query_texts=[query], n_results=3, where={"user_id": user_id})
                docs = result.get("documents", [[]])[0]
                metadatas = result.get("metadatas", [[]])[0]
                matches.extend(
                    {"source": "chroma", "summary": doc, "metadata": metadata}
                    for doc, metadata in zip(docs, metadatas)
                )
            except Exception:
                pass
        return matches

    async def save_trip(self, trip: dict[str, Any]) -> None:
        trip = {**trip, "created_at": datetime.now(timezone.utc)}
        if self._mongo_collection is not None:
            self._mongo_collection.update_one({"trip_id": trip["trip_id"]}, {"$set": trip}, upsert=True)
        else:
            self._fallback_trips[trip["trip_id"]] = trip

    async def get_trip(self, trip_id: str) -> dict[str, Any] | None:
        if self._mongo_collection is not None:
            return self._mongo_collection.find_one({"trip_id": trip_id}, {"_id": 0})
        return self._fallback_trips.get(trip_id)

    async def save_preferences(self, trip_id: str, request: dict[str, Any], summary: str) -> None:
        if self._chroma_collection is None:
            return
        user_id = request.get("user_id", "demo-user")
        destination = request.get("destination", "")
        text = (
            f"{request.get('travel_type')} trip to {destination} with "
            f"{request.get('hotel_preferences')} hotels, {request.get('food_preferences')} food, "
            f"{request.get('transport_preferences')} transport. {summary}"
        )
        try:
            self._chroma_collection.upsert(
                ids=[trip_id],
                documents=[text],
                metadatas=[{"user_id": user_id, "destination": destination}],
            )
        except Exception:
            return


memory_store = MemoryStore()
