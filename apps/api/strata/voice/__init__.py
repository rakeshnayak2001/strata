"""Voice: another way in and out of the same agent.

    microphone -> speech-to-text -> AgentService -> spoken version -> text-to-speech -> speaker

Nothing here retrieves, answers or judges. `session.py` hands the transcript to
the same `AgentService` that serves typed questions, and `spoken.py` turns the
checked answer into a few sentences that each passed the groundedness check.
"""
