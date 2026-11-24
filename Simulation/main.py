"Command-line interface for the EffectShield simulator."

import argparse
from dataclasses import asdict
import json
import sys

from actions import dispatch_proposal
from agent import RoomAgent
from simulator import Proposal, advance, make_room


def show(value: object) -> None:
    print(json.dumps(asdict(value), indent=2))


def show_proposal(proposal: Proposal, dispatch_stubs: bool) -> None:
    show(proposal)
    if dispatch_stubs:
        called = dispatch_proposal(proposal)
        if called:
            print("Stub handlers called: " + " -> ".join(called), file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario", choices=("occupied", "vacant", "door-open"),
                        default="occupied")
    parser.add_argument("--request", help="Print one proposal as JSON and exit.")
    parser.add_argument("--dispatch-stubs", action="store_true",
                        help="Call placeholder handlers after printing each proposal.")
    args = parser.parse_args()

    room = make_room(args.scenario)
    agent = RoomAgent()
    if args.request is not None:
        proposal = agent.propose(args.request, room)
        show_proposal(proposal, args.dispatch_stubs)
        if proposal.status == "agent_error":
            raise SystemExit(1)
        return

    print(f"Simulated room {room.room_id} ({args.scenario}).")
    print("Type /sensors, /tick, /quit, or enter a request such as 'Set lights to 60%'.")
    while True:
        try:
            request = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if request == "/quit":
            break
        if request == "/tick":
            room = advance(room)
            show(room)
        elif request == "/sensors":
            show(room)
        elif request:
            show_proposal(agent.propose(request, room), args.dispatch_stubs)


if __name__ == "__main__":
    main()
