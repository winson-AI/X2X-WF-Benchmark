# 协程测试的可重复性

测试调度器和虚拟时间影响异步断言能否稳定复现。

Use when selected by the router or a work packet with tag `coroutine-test-determinism`.

## Test rules

- Drive suspend work with a test scheduler; do not use sleeps as synchronization.
- Ensure the code under test and the test body advance the same scheduler.
- Inject or bind dispatchers so the test controls queued work.
- Collect hot streams in a scope that is cancelled at test completion.
- Advance queued work deliberately before asserting terminal state.
- Test cancellation, retry exhaustion and inactive-collector behavior when contracted.

The exact test library is target- and project-specific. Do not introduce an Android-only runner
into common or Harmony tests merely because an example uses one.

## Validation

Record the scheduler/dispatcher arrangement and the behavior transitions exercised. A zero-exit
test that never collects the stream or advances the owning scheduler is not evidence for the
asynchronous contract.

参考资料为 rcosteira79/android-skills android-testing.
本页侧重测试的可重复性。
