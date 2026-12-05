import { describe, expect, test } from "bun:test"
import {
  IVY_DEFAULTS,
  ivyContextPercent,
  ivyEffortForKey,
  ivyEffortKind,
  ivyEffortLevels,
  ivyEffortPosition,
  ivyMessageTotal,
  ivyRingColors,
  ivySessionTotal,
} from "./settings"

describe("effort slider", () => {
  test("default leads the model's own variants", () => {
    expect(ivyEffortLevels(["low", "high", "max"])).toEqual(["default", "low", "high", "max"])
    expect(ivyEffortLevels(["default", "low"])).toEqual(["default", "low"])
  })

  test("the level kind drives the spark intensity", () => {
    expect(ivyEffortKind("default")).toBe("medium")
    expect(ivyEffortKind("low")).toBe("low")
    expect(ivyEffortKind("high")).toBe("high")
    expect(ivyEffortKind("max")).toBe("xhigh")
    expect(ivyEffortKind("xhigh")).toBe("xhigh")
  })

  test("keyboard moves one level and clamps at both ends", () => {
    expect(ivyEffortForKey("ArrowRight", 1, 4)).toBe(2)
    expect(ivyEffortForKey("ArrowUp", 1, 4)).toBe(2)
    expect(ivyEffortForKey("ArrowLeft", 0, 4)).toBe(0)
    expect(ivyEffortForKey("ArrowDown", 3, 4)).toBe(2)
    expect(ivyEffortForKey("Home", 2, 4)).toBe(0)
    expect(ivyEffortForKey("End", 1, 4)).toBe(3)
    expect(ivyEffortForKey("Enter", 1, 4)).toBeUndefined()
  })

  test("a one-level slider sits at the end", () => {
    expect(ivyEffortPosition(0, 1)).toBe(1)
    expect(ivyEffortPosition(0, 4)).toBe(0)
    expect(ivyEffortPosition(3, 4)).toBe(1)
  })
})

describe("token maths", () => {
  const tokens = { input: 1200, output: 300, reasoning: 50, cache: { read: 800, write: 100 } }

  test("one reply totals every billed side", () => {
    expect(ivyMessageTotal(tokens)).toBe(2450)
  })

  test("a session total counts assistant replies only", () => {
    expect(
      ivySessionTotal([
        { type: "user", tokens },
        { type: "assistant", tokens },
        { type: "assistant", tokens: { input: 10, output: 0, reasoning: 0, cache: { read: 0, write: 0 } } },
      ]),
    ).toBe(2460)
  })

  test("context percent clamps and accepts an unknown limit", () => {
    expect(ivyContextPercent(20_064, 100_000)).toBe(20)
    expect(ivyContextPercent(200_000, 100_000)).toBe(100)
    expect(ivyContextPercent(undefined, 100_000)).toBeNull()
    expect(ivyContextPercent(10, undefined)).toBeNull()
  })
})

describe("theme defaults and palettes", () => {
  test("ring colours follow the effort palette when set to match", () => {
    expect(ivyRingColors({ efColors: "ocean", ringColors: "match" })[0]).toBe("#1f6fff")
    expect(ivyRingColors({ efColors: "ocean", ringColors: "aurora" })[0]).toBe("var(--ivyt-accent)")
  })

  test("defaults match the injected theme", () => {
    expect(IVY_DEFAULTS.efColors).toBe("inferno")
    expect(IVY_DEFAULTS.ringColors).toBe("match")
    expect(IVY_DEFAULTS.ringMode).toBe("spin")
    expect(IVY_DEFAULTS.liveCounter).toBe(true)
    expect(IVY_DEFAULTS.motion).toBe(true)
    expect(IVY_DEFAULTS.mascotPick).toEqual(["ember", "plum", "bubbles", "dill"])
  })
})
