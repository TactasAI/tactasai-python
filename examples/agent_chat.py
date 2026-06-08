import os

from tactasai import TactasAI


def main() -> None:
    client = TactasAI()
    workspace_id = os.environ["TACTASAI_WORKSPACE_ID"]

    session = client.create_session(workspace_id, title="Python SDK example")
    response = client.submit_message(
        workspace_id,
        session["ID"],
        content_text="What changed in our latest roadmap?",
    )

    print(f"queued run: {response['run']['ID']}")


if __name__ == "__main__":
    main()
