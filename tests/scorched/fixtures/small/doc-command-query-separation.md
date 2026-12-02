# Command Query Separation

CQS separates methods that change state (commands) from methods that return data (queries). A command never returns a value; a query never changes state. Simplifies reasoning about side effects.
