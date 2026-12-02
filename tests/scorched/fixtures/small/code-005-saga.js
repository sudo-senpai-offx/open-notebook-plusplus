class SagaOrchestrator {
  constructor(steps) {
    this._steps = steps;
  }

  async run(input) {
    const completed = [];
    for (const step of this._steps) {
      try {
        await step.execute(input);
        completed.push(step);
      } catch (err) {
        for (const undone of completed.reverse()) {
          await undone.compensate(input);
        }
        throw err;
      }
    }
  }
}