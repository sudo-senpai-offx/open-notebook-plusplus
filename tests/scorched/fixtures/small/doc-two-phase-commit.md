# Two-Phase Commit

2PC coordinates distributed transactions with a prepare phase (all participants vote) and a commit phase. It blocks if the coordinator fails, which is why sagas are preferred for long-running business processes.
