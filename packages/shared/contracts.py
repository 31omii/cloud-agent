from typing import TypedDict


class CurrentUser(TypedDict):
    id: int
    username: str
    providers: list[str]
