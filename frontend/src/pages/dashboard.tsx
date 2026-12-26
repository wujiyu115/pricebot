import { useQuery } from "@tanstack/react-query"
import { AlertTriangle, CircleAlert, CircleCheck, RefreshCw } from "lucide-react"
import { api } from "@/api/client"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card"
import { Skeleton } from "@/components/ui/skeleton"
import { Sparkline } from "@/components/sparkline"
import { cn } from "@/lib/utils"
import type { Quote } from "@/types"

function fmtTime(ts: number | null | undefined): string {
    if (!ts) return "-"
    return new Date(ts * 1000).toLocaleTimeString("zh-CN", { hour12: false })
}

/** 标题区徽章用的短标符：URL 类 symbol 只留末段路径（完整值进 title 悬浮提示）。 */
function shortSymbol(symbol: string): string {
    if (!/^https?:\/\//i.test(symbol)) return symbol
    try {
        const u = new URL(symbol)
        const seg = u.pathname.split("/").filter(Boolean).pop() ?? ""
        const core = seg.replace(/\.(?:html?|php|aspx?|htm)$/i, "")
        if (!core) return u.hostname.replace(/^www\./, "")
        // 形如 100012043978（京东 SKU）/ d.aspx?id=N 取查询参数
        if (core.toLowerCase() === "d" && u.searchParams.get("id")) return `id ${u.searchParams.get("id")}`
        return core
    } catch {
        return symbol.length > 24 ? `${symbol.slice(0, 22)}…` : symbol
    }
}

function QuoteCard({
    name,
    symbol,
    quote,
    targetId,
}: {
    name: string
    symbol: string
    quote: Quote | null
    targetId: string
}) {
    const last = quote?.last ?? null
    const pct =
        quote?.prev_close && quote.last ? ((quote.last - quote.prev_close) / quote.prev_close) * 100 : null
    const ex = (quote?.extra ?? {}) as Record<string, unknown>
    // 库存类标的（礼品卡补货监控）：last 是「有货面额数」而不是价格
    const isStock = ex.kind === "stock"
    const inStock = ex.in_stock === true
    const stockCount = typeof ex.stock_count === "number" ? ex.stock_count : (last ?? 0)
    const skuTotal = typeof ex.sku_total === "number" ? ex.sku_total : null
    const stockUnit = typeof ex.stock_unit === "string" && ex.stock_unit ? ex.stock_unit : "面额"
    const stockItems = Array.isArray(ex.items)
        ? (ex.items as Array<Record<string, unknown>>).filter((i) => typeof i === "object" && i !== null)
        : []
    const histLow = typeof ex.hist_low === "number" ? ex.hist_low : null
    const status = typeof ex.status === "string" && ex.status ? ex.status : ""
    const mall = typeof ex.mall === "string" && ex.mall ? ex.mall : ""
    // 历史最低低于现价时标绿（现在买比历史最低贵）
    const aboveLow = histLow != null && last != null && histLow > 0 && last > histLow
    return (
        <Card className="min-w-0 [overflow-wrap:anywhere]">
            <CardHeader className="pb-2 max-sm:px-4">
                <CardTitle className="flex flex-wrap items-center justify-between gap-2 text-base">
                    <span>{name}</span>
                    <div className="ml-auto flex min-w-0 items-center gap-2">
                        {!isStock && <Sparkline targetId={targetId} />}
                        <Badge
                            variant="outline"
                            title={symbol}
                            className="max-w-32 font-mono text-xs text-muted-foreground"
                        >
                            {shortSymbol(symbol)}
                        </Badge>
                    </div>
                </CardTitle>
            </CardHeader>
            <CardContent className="max-sm:px-4">
                {last == null ? (
                    <Skeleton className="h-10 w-32" />
                ) : isStock ? (
                    <div>
                        <div className="flex items-baseline gap-2">
                            <span
                                className={cn(
                                    "text-3xl font-semibold",
                                    inStock ? "text-green-600" : "text-muted-foreground",
                                )}
                            >
                                {inStock ? "有货" : "售罄"}
                            </span>
                            <span className="text-sm text-muted-foreground tabular-nums">
                                {stockCount}/{skuTotal ?? "?"} 个{stockUnit}
                            </span>
                        </div>
                        {inStock && stockItems.length > 0 && (
                            <div className="mt-2 space-y-0.5 text-xs">
                                {stockItems.slice(0, 6).map((item, idx) => (
                                    <div
                                        key={idx}
                                        className="flex items-center justify-between gap-2 text-muted-foreground"
                                    >
                                        <span className="truncate">{String(item.name ?? "")}</span>
                                        {typeof item.price === "number" && (
                                            <span className="shrink-0 tabular-nums">¥{item.price.toFixed(2)}</span>
                                        )}
                                    </div>
                                ))}
                                {stockItems.length > 6 && (
                                    <div className="text-muted-foreground">… 等 {stockItems.length} 个{stockUnit}</div>
                                )}
                            </div>
                        )}
                    </div>
                ) : (
                    <div>
                        <div className="flex flex-wrap items-baseline gap-2">
                            <span className="text-2xl font-semibold tabular-nums sm:text-3xl">{last.toFixed(2)}</span>
                            <span className="text-sm text-muted-foreground">{quote?.unit ?? ""}</span>
                            {pct != null && (
                                <span
                                    className={cn(
                                        "ml-auto text-sm font-medium tabular-nums",
                                        pct >= 0 ? "text-red-600" : "text-green-600",
                                    )}
                                >
                                    {pct >= 0 ? "▲" : "▼"} {pct.toFixed(2)}%
                                </span>
                            )}
                        </div>
                        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                            {quote?.bid != null && <span>买一 {quote.bid.toFixed(2)}</span>}
                            {quote?.ask != null && <span>卖一 {quote.ask.toFixed(2)}</span>}
                            {quote?.prev_close != null && (
                                <span>{quote.reference_label ?? "昨收"} {quote.prev_close.toFixed(2)}</span>
                            )}
                            {quote?.low != null && quote?.high != null && (
                                <span>
                                    区间 {quote.low.toFixed(2)}–{quote.high.toFixed(2)}
                                </span>
                            )}
                            {histLow != null && histLow > 0 && (
                                <span className={aboveLow ? "text-green-600" : "text-red-600"}>
                                    历史最低 {histLow.toFixed(2)}
                                    {typeof ex.hist_low_date === "string" && ex.hist_low_date
                                        ? `（${String(ex.hist_low_date).slice(0, 10)}）`
                                        : ""}
                                </span>
                            )}
                            {mall && <span>{mall}</span>}
                            {status && (
                                <Badge variant="secondary" className="h-4 px-1.5 text-[10px]">
                                    {status}
                                </Badge>
                            )}
                        </div>
                    </div>
                )}
            </CardContent>
        </Card>
    )
}

function DailyChart({ rows }: { rows: Array<[string, number, number, number, number]> }) {
    if (rows.length < 2) return <Skeleton className="h-44 w-full" />
    const prices = rows.flatMap((r) => [r[2], r[3], r[4]]).filter((p) => p > 0)
    const min = Math.min(...prices)
    const max = Math.max(...prices)
    const span = max - min || 1
    const w = 600
    const h = 120
    const pts = rows.map((r, i) => {
        const x = (i / (rows.length - 1)) * w
        const y = h - ((r[2] - min) / span) * h
        return `${x.toFixed(1)},${y.toFixed(1)}`
    })
    const lastClose = rows[rows.length - 1][2]
    const firstClose = rows[0][2]
    const up = lastClose >= firstClose
    return (
        <div className="space-y-2">
            <svg viewBox={`0 0 ${w} ${h}`} className="h-32 w-full" preserveAspectRatio="none">
                <polyline
                    points={pts.join(" ")}
                    fill="none"
                    strokeWidth={2}
                    className={up ? "stroke-red-500" : "stroke-green-500"}
                />
            </svg>
            <div className="flex flex-wrap justify-between gap-1 text-xs text-muted-foreground">
                <span>{rows[0][0]}</span>
                <span className="max-sm:order-last max-sm:w-full max-sm:text-center">
                    区间 {min.toFixed(2)} ~ {max.toFixed(2)}
                </span>
                <span>{rows[rows.length - 1][0]}</span>
            </div>
        </div>
    )
}

export function DashboardPage() {
    const { data: dash, isLoading, refetch, isFetching } = useQuery({
        queryKey: ["dashboard"],
        queryFn: api.dashboard,
        refetchInterval: 10_000,
    })
    const { data: daily } = useQuery({
        queryKey: ["daily", "Au99.99"],
        queryFn: () => api.dailyKline("Au99.99", 90),
        staleTime: 3600_000,
    })

    if (isLoading || !dash) {
        return (
            <div className="grid gap-4 md:grid-cols-2">
                <Skeleton className="h-40" />
                <Skeleton className="h-40" />
            </div>
        )
    }

    return (
        <div className="space-y-6">
            <div className="flex items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted-foreground">
                    <span className="flex items-center gap-1.5">
                        {dash.engine.running ? (
                            <>
                                <CircleCheck className="size-4 text-green-600" /> 监控运行中
                            </>
                        ) : (
                            <>
                                <CircleAlert className="size-4 text-red-600" /> 引擎未运行
                            </>
                        )}
                    </span>
                    <span>轮询 {dash.engine.interval_seconds}s</span>
                    <span className="max-sm:w-full">
                        标的 {dash.counts.targets_enabled}/{dash.counts.targets} · 规则{" "}
                        {dash.counts.rules_enabled}/{dash.counts.rules}
                    </span>
                </div>
                <Button variant="outline" size="sm" onClick={() => refetch()} disabled={isFetching}>
                    <RefreshCw className={cn("size-4", isFetching && "animate-spin")} />
                    刷新
                </Button>
            </div>

            <div className="grid gap-4 md:grid-cols-2">
                {dash.quotes.map((q) => (
                    <QuoteCard
                        key={q.target_id}
                        targetId={q.target_id}
                        name={q.name}
                        symbol={q.symbol}
                        quote={q.quote}
                    />
                ))}
            </div>

            <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <Card>
                    <CardHeader className="pb-2">
                        <CardTitle className="text-base">Au99.99 日线走势（近 90 交易日，上金所官网）</CardTitle>
                    </CardHeader>
                    <CardContent>
                        <DailyChart rows={daily ?? []} />
                    </CardContent>
                </Card>

                <Card>
                    <CardHeader className="pb-2">
                        <CardTitle className="text-base">最近告警</CardTitle>
                    </CardHeader>
                    <CardContent className="space-y-2">
                        {dash.recent_alerts.length === 0 ? (
                            <p className="py-8 text-center text-sm text-muted-foreground">暂无告警记录</p>
                        ) : (
                            dash.recent_alerts.slice(0, 6).map((a) => (
                                <div key={a.id} className="flex items-start gap-2 rounded-md border p-2 text-sm">
                                    <AlertTriangle className="mt-0.5 size-4 shrink-0 text-amber-600" />
                                    <div className="min-w-0">
                                        <div className="flex flex-wrap items-center gap-2">
                                            <span className="font-medium [overflow-wrap:anywhere]">{a.rule_name}</span>
                                            {a.price != null && (
                                                <span className="tabular-nums text-muted-foreground">
                                                    @{a.price.toFixed(2)}
                                                </span>
                                            )}
                                        </div>
                                        <p className="truncate text-xs text-muted-foreground">
                                            {fmtTime(a.ts)} ·{" "}
                                            {a.results.some((r) => r.ok)
                                                ? "已推送"
                                                : "推送失败: " + (a.results[0]?.detail ?? "无渠道")}
                                        </p>
                                    </div>
                                </div>
                            ))
                        )}
                    </CardContent>
                </Card>
            </div>
        </div>
    )
}
