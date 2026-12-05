import { For, Show, createMemo, createResource } from "solid-js"
import { useLanguage } from "@/runtime/i18n/language"
import { useServerSDK } from "@/runtime/server/client"
import { ServerProvider } from "@/runtime/server/current"
import { useServers } from "@/runtime/server/registry"
import { useSettings } from "@/settings/model"
import { IVY_WAR_AND_PEACE_TOKENS, type IvyUsageTab } from "./settings"

const fmt = (value: number) =>
  value >= 1e9 ? (value / 1e9).toFixed(value >= 1e10 ? 0 : 1) + "B" : value >= 1e6
    ? (value / 1e6).toFixed(value >= 1e7 ? 0 : 1) + "M"
    : value >= 1e4
      ? (value / 1e3).toFixed(0) + "K"
      : Math.round(value).toLocaleString()

const pct = (value: number, total: number) => (total ? (100 * value) / total : 0)
const dayText = (day: string) => day.slice(5)

/**
 * Home renders outside every server's context; enter the current server's context
 * before the box calls the server SDK.
 */
export function IvyUsageBoxHost() {
  const servers = useServers()
  const conn = createMemo(() => servers.list.find(servers.current))

  return (
    <Show when={conn()} keyed>
      {(server) => (
        <ServerProvider conn={server}>
          <IvyUsageBox />
        </ServerProvider>
      )}
    </Show>
  )
}

/**
 * Home usage: the same local database counters the settings page reads, queried
 * by the server (never on the UI thread) and shown in three tabs.
 */
export function IvyUsageBox() {
  const settings = useSettings()
  const language = useLanguage()
  const sdk = useServerSDK()
  const ivy = () => settings.ivy.current()
  const [info, { refetch }] = createResource(
    () => ivy().usageBox,
    async (enabled) => (enabled ? sdk.api.experimental.localUsage.local() : undefined),
  )

  const days = createMemo(() => (ivy().usageRange === "7d" ? 7 : ivy().usageRange === "30d" ? 30 : 90))
  const history = createMemo(() => (info()?.history ?? []).slice(-days()))
  const counters = createMemo(() => info()?.counters)
  const range = createMemo(() => {
    const rows = history()
    const tokens = rows.reduce((sum, row) => sum + row.tokens, 0)
    const requests = rows.reduce((sum, row) => sum + row.requests, 0)
    const cost = rows.reduce((sum, row) => sum + row.cost, 0)
    return { tokens, requests, cost }
  })
  const models = createMemo(() => {
    const map = new Map<string, { model: string; tokens: number; requests: number }>()
    for (const row of history()) {
      for (const model of row.models) {
        const entry = map.get(model.model) ?? { model: model.model, tokens: 0, requests: 0 }
        entry.tokens += model.tokens
        entry.requests += model.requests
        map.set(model.model, entry)
      }
    }
    return [...map.values()].sort((a, b) => b.tokens - a.tokens)
  })
  const daily = createMemo(() => {
    const byDay = new Map(history().map((row) => [row.day, row.tokens]))
    const out: { day: string; tokens: number }[] = []
    for (let index = days() - 1; index >= 0; index--) {
      const date = new Date(Date.now() - index * 86_400_000)
      const day = `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`
      out.push({ day, tokens: byDay.get(day) ?? 0 })
    }
    return out
  })
  const peak = createMemo(() => Math.max(1, ...daily().map((row) => row.tokens)))

  const tabs: { id: IvyUsageTab; label: string }[] = [
    { id: "overview", label: "Overview" },
    { id: "models", label: "Models" },
    { id: "daily", label: "Daily" },
  ]

  return (
    <Show when={ivy().enabled && ivy().usageBox}>
      <div id="ivyt-usage">
        <div class="hd">
          <div class="ivyt-seg">
            <For each={tabs}>
              {(tab) => (
                <button
                  type="button"
                  class={ivy().usageTab === tab.id ? "on" : ""}
                  onClick={() => settings.ivy.patch({ usageTab: tab.id })}
                >
                  {tab.label}
                </button>
              )}
            </For>
          </div>
          <div class="hd-r">
            <button type="button" class="ic" title="Refresh" onClick={() => refetch()}>
              ↻
            </button>
            <button type="button" class="ic" title="Hide (turn back on in Theme Studio)" onClick={() => settings.ivy.patch({ usageBox: false })}>
              −
            </button>
          </div>
        </div>

        <Show when={!info.loading} fallback={<div class="empty">Reading your local IVY sessions…</div>}>
          <Show when={info()} fallback={<div class="empty">No local usage yet.</div>}>
            {(data) => (
              <>
                <div class="fl">
                  <div class="ivyt-seg">
                    <For each={["7d", "30d", "all"] as const}>
                      {(range) => (
                        <button
                          type="button"
                          class={ivy().usageRange === range ? "on" : ""}
                          onClick={() => settings.ivy.patch({ usageRange: range })}
                        >
                          {range === "all" ? "All" : range}
                        </button>
                      )}
                    </For>
                  </div>
                </div>

                <Show when={ivy().usageTab === "overview"}>
                  <div class="tiles">
                    <div class="tile">
                      <div class="lbl">Sessions</div>
                      <div class="val">{(counters()?.sessions ?? 0).toLocaleString()}</div>
                      <div class="sub">{info()?.sessionsWithUsage ?? 0} with usage</div>
                    </div>
                    <div class="tile">
                      <div class="lbl">Requests</div>
                      <div class="val">{fmt(range().requests)}</div>
                      <div class="sub">assistant replies</div>
                    </div>
                    <div class="tile">
                      <div class="lbl">Total tokens</div>
                      <div class="val">{fmt(range().tokens)}</div>
                      <div class="sub">in the selected range</div>
                    </div>
                    <div class="tile">
                      <div class="lbl">Active days</div>
                      <div class="val">{history().length.toLocaleString()}</div>
                      <div class="sub">{ivy().usageRange === "all" ? "all time" : `last ${ivy().usageRange}`}</div>
                    </div>
                    <div class="tile">
                      <div class="lbl">Cache read</div>
                      <div class="val">{fmt(counters()?.tokensCacheRead ?? 0)}</div>
                      <div class="sub">of {fmt((counters()?.tokensInput ?? 0) + (counters()?.tokensCacheRead ?? 0))} input</div>
                    </div>
                    <div class="tile">
                      <div class="lbl">Total cost</div>
                      <div class="val">{new Intl.NumberFormat(language.intl(), { style: "currency", currency: "USD" }).format(range().cost)}</div>
                      <div class="sub">in the selected range</div>
                    </div>
                  </div>
                  <div class="fun">
                    {range().tokens
                      ? `You've used ~${Math.round(range().tokens / IVY_WAR_AND_PEACE_TOKENS).toLocaleString()}× the tokens in War and Peace.`
                      : "No usage in this range yet."}
                  </div>
                </Show>

                <Show when={ivy().usageTab === "models"}>
                  <Show when={models().length} fallback={<div class="empty">No model activity in this range.</div>}>
                    <div class="mleg">
                      <For each={models().slice(0, 8)}>
                        {(model) => (
                          <div class="mrow">
                            <span class="sq" />
                            <span class="mname" title={model.model}>{model.model}</span>
                            <span class="mstat">{fmt(model.tokens)} tok · {model.requests.toLocaleString()} replies</span>
                            <b class="mshare">{pct(model.tokens, range().tokens).toFixed(1)}%</b>
                          </div>
                        )}
                      </For>
                    </div>
                  </Show>
                </Show>

                <Show when={ivy().usageTab === "daily"}>
                  <div class="bars">
                    <For each={daily()}>
                      {(row) => (
                        <div class="bar" title={`${row.day}\n${fmt(row.tokens)} tokens`}>
                          <i style={{ height: `${Math.max(row.tokens ? 3 : 0, (100 * row.tokens) / peak())}%` }} />
                        </div>
                      )}
                    </For>
                  </div>
                  <div class="axis">
                    <span>{dayText(daily()[0]?.day ?? "")}</span>
                    <span>today</span>
                  </div>
                </Show>
              </>
            )}
          </Show>
        </Show>

        <div class="foot" title="Read from IVY's local session database, off the UI thread">
          Counts sessions saved on this PC
        </div>
      </div>
    </Show>
  )
}
