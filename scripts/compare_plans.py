"""Measure tool calls and distinct starts on the same synthetic tasks."""

from ewertrace.agent import Agent
from ewertrace.client import Client


class Counter(Client):
    def __init__(self, scenario):
        super().__init__(scenario)
        self.calls = 0

    def call(self, name, **arguments):
        self.calls += 1
        return super().call(name, **arguments)


def measure(scenario, prior, policy):
    with Counter(scenario) as client:
        agent = Agent(client, prior=prior, budget=3)
        if policy == "adaptive":
            if agent.run()["outcome"] != "verified":
                raise RuntimeError("Agent did not meet the goal")
        else:
            # Use the same discovery, receipts, polling and audit as the agent.
            identity, jobs = agent.plans()
            if policy == "widest":
                jobs = jobs[-1:]
            elif policy != "stepwise":
                raise ValueError(policy)
            for job in jobs[:agent.budget]:
                if agent.sample(job, identity) >= prior:
                    break
            else:
                raise RuntimeError("Comparison policy did not meet the goal")

        # Verify the count out of band so the measurement excludes this extra call.
        starts = Client.call(client, "get_status")["started"]
        windows = [e["profile"] for e in agent.events if e["step"] == "arm"]
        audits = [e["prior"] for e in agent.events if e["step"] == "audit"]
        if not (starts == len(windows) == len(audits) and audits[-1] >= prior):
            raise RuntimeError("Start count or measured history disagrees with the report")
        return starts, client.calls, windows, audits


def main():
    print("scenario   goal policy      starts calls  windows / observed history")
    for scenario, prior in (("normal", 4), ("normal", 2), ("shortfall", 2)):
        for policy in ("stepwise", "adaptive", "widest"):
            starts, calls, windows, audits = measure(scenario, prior, policy)
            print(f"{scenario:10} {prior:4} {policy:10} {starts:6} {calls:5}  "
                  f"{' > '.join(windows)} / {audits}")


if __name__ == "__main__":
    main()
