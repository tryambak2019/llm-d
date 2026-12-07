# Lifecycle test with five actors

- **Methods:** Always-on and Wake on completion
- **Repetitions per method:** 3
- **Actors per test:** 5
- **Mock inference wait:** 2 seconds

## Total running time for all actors

![Total running time for all actors using each method across three tests.](artifacts/five-actor/actor-worker-seconds.svg)

Each bar adds the running time of all five actors in that test.

## End-to-end completion time

![End-to-end completion time for the two methods across three tests.](artifacts/five-actor/application-latency.svg)

## Next test: real inference

![Empty chart reserved for end-to-end completion time with real inference. No data has been collected; a GPU or TPU is required.](artifacts/five-actor/real-inference-placeholder.svg)

For detailed measurements and methodology, see [RESULTS.md](RESULTS.md).
