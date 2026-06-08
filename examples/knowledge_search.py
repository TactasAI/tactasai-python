import os

from tactasai import SEARCH_MODE_HYBRID, TactasAI


def main() -> None:
    client = TactasAI()
    workspace_id = os.environ["TACTASAI_WORKSPACE_ID"]

    results = client.search_knowledge(
        workspace_id,
        query="latest roadmap",
        mode=SEARCH_MODE_HYBRID,
        limit=5,
    )

    for result in results:
        print(f"{result.get('score', 0):.2f} {result.get('title', '')}")


if __name__ == "__main__":
    main()
