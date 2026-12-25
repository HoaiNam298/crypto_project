import { Component, computed, inject, signal, Input, OnInit } from '@angular/core';
import { DatePipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { takeUntilDestroyed, toObservable } from '@angular/core/rxjs-interop';
import { catchError, exhaustMap, forkJoin, map, of, switchMap, timeout, timer } from 'rxjs';
import { AnalysisData, Api, Candle, Decision, Envelope, Reason } from './api';
import { PriceChart } from './price-chart';
import { KnowledgeExplanation } from './knowledge-explanation';

interface QueryState {
  symbol: string;
  interval: string;
  strategy: string;
  execution_mode: string;
  direction: string;
  evaluation_status: string;
  offset: number;
  ranking: string;
  market_offset: number;
  refresh: number;
  decision_id: number;
  reference_to: string;
}
interface Bundle {
  analysis: Envelope<AnalysisData | null>;
  candles: Envelope<Candle[]>;
  history: Envelope<Decision[]>;
  markets: Envelope<any[]>;
}

@Component({
  selector: 'app-dashboard',
  imports: [DatePipe, FormsModule, PriceChart, KnowledgeExplanation],
  templateUrl: './dashboard.html',
  styleUrl: './dashboard.scss',
})
export class Dashboard implements OnInit {
  @Input() set selection(value: Partial<QueryState> | null) {
    if (value) this.change(value);
  }
  protected readonly versions = signal<{ key: string; active: boolean }[]>([
    { key: 'TREND_V1', active: true },
    { key: 'BASE_PREV_RETURN_V1', active: true },
  ]);
  protected readonly knowledge = signal<Record<string, any>>({});
  protected async loadKnowledge() {
    try {
      const r = await this.api.read<any[]>('/knowledge');
      this.knowledge.set(Object.fromEntries(r.data.map((d) => [d.id, d])));
    } catch {
      this.knowledge.set({});
    }
  }
  ngOnInit() {
    void this.api
      .read<{ key: string; active: boolean }[]>('/strategy-versions')
      .then((r) => {
        if (r.data.length) this.versions.set(r.data);
      })
      .catch(() => {});
    void this.loadKnowledge();
  }
  protected readonly api = inject(Api);
  protected readonly query = signal<QueryState>({
    symbol: 'BTCUSDT',
    interval: '15m',
    strategy: 'TREND_V1',
    execution_mode: 'LIVE',
    direction: '',
    evaluation_status: '',
    offset: 0,
    ranking: 'volume',
    market_offset: 0,
    refresh: 0,
    decision_id: 0,
    reference_to: '',
  });
  protected readonly bundle = signal<Bundle | null>(null);
  protected readonly loading = signal(true);
  protected readonly error = signal('');
  protected readonly analysis = computed(() => this.bundle()?.analysis.data ?? null);
  protected readonly evidence = computed(() => this.bundle()?.analysis.meta['evidence']);
  protected readonly source = computed(() => this.bundle()?.candles.meta['source']);
  protected readonly indicators = computed(() => this.analysis()?.snapshot.indicators ?? null);
  protected readonly hourlyConflict = computed(() => {
    const a = this.analysis();
    return (
      !!a &&
      ['UP', 'DOWN'].includes(a.decision.direction) &&
      ['UP', 'DOWN'].includes(a.hourly?.context ?? '') &&
      a.decision.direction !== a.hourly?.context
    );
  });
  protected readonly latestCandle = computed(() => this.bundle()?.candles.data.at(-1));
  protected readonly indicatorCards = computed(() => [
    {
      label: 'EMA 20',
      key: 'EMA',
      unit: 'USDT',
      value: this.indicators()?.ema20,
    },
    {
      label: 'EMA 50',
      key: 'EMA',
      unit: 'USDT',
      value: this.indicators()?.ema50,
    },
    {
      label: 'RSI 14',
      key: 'RSI',
      unit: 'điểm',
      value: this.indicators()?.rsi14,
    },
    {
      label: 'ATR 14',
      key: 'ATR',
      unit: 'USDT',
      value: this.indicators()?.atr14,
    },
    {
      label: 'Volume tương đối',
      key: 'RELATIVE_VOLUME',
      unit: 'lần',
      value: this.indicators()?.relative_volume,
    },
  ]);
  constructor() {
    toObservable(this.query)
      .pipe(
        switchMap((q) => {
          this.bundle.set(null);
          this.loading.set(true);
          this.error.set('');
          const context = {
            symbol: q.symbol,
            interval: q.interval,
            strategy: q.strategy,
            execution_mode: q.execution_mode,
          };
          return timer(0, 5000).pipe(
            exhaustMap(() =>
              forkJoin({
                analysis: this.api.get<AnalysisData | null>(`/symbols/${q.symbol}/analysis`, {
                  ...context,
                  ...(q.decision_id ? { decision_id: q.decision_id } : {}),
                }),
                candles: this.api.get<Candle[]>(`/symbols/${q.symbol}/candles`, {
                  interval: q.interval,
                  limit: 200,
                  ...(q.reference_to ? { to: q.reference_to, include_current: 'false' } : {}),
                }),
                history: this.api.get<Decision[]>('/signals', {
                  ...context,
                  direction: q.direction,
                  evaluation_status: q.evaluation_status,
                  limit: 8,
                  offset: q.offset,
                }),
                markets: this.api.get<any[]>('/markets', {
                  ranking: q.ranking,
                  limit: 6,
                  offset: q.market_offset,
                }),
              }).pipe(
                timeout(8000),
                map((data) => ({ data, error: false })),
                catchError(() => of({ data: null, error: true })),
              ),
            ),
          );
        }),
        takeUntilDestroyed(),
      )
      .subscribe((result) => {
        this.loading.set(false);
        if (result.error) {
          this.error.set('Chưa cập nhật được dữ liệu. Những giá trị đang thấy là lần tải trước.');
        } else {
          this.bundle.set(result.data);
          this.error.set('');
        }
      });
  }
  protected change(patch: Partial<QueryState>) {
    // Clear the old coin/timeframe synchronously before Angular renders the new labels.
    this.bundle.set(null);
    this.loading.set(true);
    this.error.set('');
    this.query.update((q) => ({
      ...q,
      ...patch,
      offset: patch.offset ?? 0,
      decision_id: patch.decision_id ?? 0,
      reference_to: patch.reference_to ?? '',
    }));
  }
  protected fmt(value: unknown, digits = 2): string {
    if (value == null || value === '') return '—';
    const n = Number(value);
    if (!Number.isFinite(n)) return '—';
    return n.toLocaleString('en-US', { maximumFractionDigits: Math.abs(n) < 1 ? 8 : digits });
  }
  protected fraction(
    value: { numerator: number; denominator: number; value: string | null } | undefined,
  ): string {
    if (!value || value.value === null) return 'N/A (0 mẫu)';
    return `${this.fmt(Number(value.value) * 100, 2)}% (${value.numerator}/${value.denominator})`;
  }
  protected direction(value: string | null | undefined) {
    return (
      (
        {
          UP: 'Thiên về tăng',
          DOWN: 'Thiên về giảm',
          ABSTAIN: 'Không nhận định hướng',
          FLAT: 'Trung tính',
        } as Record<string, string>
      )[value ?? ''] ?? 'Chưa đủ dữ liệu'
    );
  }
  protected context(value: string | undefined) {
    return (
      (
        { UP: 'Bối cảnh tăng', DOWN: 'Bối cảnh giảm', MIXED: 'Hỗn hợp / chưa rõ' } as Record<
          string,
          string
        >
      )[value ?? ''] ?? 'Chưa đủ dữ liệu'
    );
  }
  protected quality(value: string | undefined) {
    return (
      (
        {
          FRESH: 'Dữ liệu mới',
          STALE: 'Nguồn chậm / mất kết nối',
          INCOMPLETE: 'Dữ liệu chưa đầy đủ',
        } as Record<string, string>
      )[value ?? ''] ?? 'Đang kiểm tra nguồn'
    );
  }
  protected state(value: string) {
    return (
      (
        { PENDING: 'Đang chờ', EVALUATED: 'Đã đánh giá', INVALID: 'Không hợp lệ' } as Record<
          string,
          string
        >
      )[value] ?? value
    );
  }
  protected reason(code: string | null | undefined) {
    const codes: Record<string, string> = {
      PENDING_CORRECTION: 'Đầu vào có correction chờ kiểm tra',
      INSUFFICIENT_WARMUP: 'Chưa đủ 250 nến đóng',
      GAP_OR_DUPLICATE: 'Chuỗi nến thiếu hoặc trùng',
      ZERO_VOLUME_BASELINE: 'Không xác định volume tương đối',
      INVALID_INPUT: 'Dữ liệu đầu vào không đủ chất lượng',
      MISSING_TARGET_DATA: 'Chưa có nến mục tiêu',
      PENDING_TARGET_CORRECTION: 'Chờ kiểm tra correction của nến mục tiêu',
      PENDING_TARGET_QUALITY: 'Nến mục tiêu chưa đủ chất lượng',
      INVALID_TARGET_DATA: 'Dữ liệu mục tiêu không hợp lệ',
    };
    return codes[code ?? ''] ?? code ?? '—';
  }
  protected rule(r: Reason) {
    const name = r.rule_code.replace(/^(UP|DOWN)_/, '');
    const names: Record<string, string> = {
      EMA_FAST_VS_SLOW: 'EMA20 so với EMA50',
      CLOSE_VS_EMA_FAST: 'Close so với EMA20',
      EMA_SLOW_SLOPE: 'Độ dốc EMA50',
      RSI_RANGE: 'Vùng RSI',
      REL_VOLUME: 'Volume tương đối',
      PREVIOUS_CLOSE_CHANGE: 'Close so với nến trước',
    };
    return (
      (r.rule_code.startsWith('UP_') ? '↑ ' : r.rule_code.startsWith('DOWN_') ? '↓ ' : '') +
      (names[name] ?? this.reason(name))
    );
  }
  protected threshold(r: Reason) {
    return Array.isArray(r.threshold)
      ? `(${r.threshold.join(', ')})`
      : `${r.operator === 'compare' ? 'so với' : r.operator} ${Number.isFinite(Number(r.threshold)) ? this.fmt(r.threshold, 4) : r.threshold}`;
  }
  protected validity(d: Decision) {
    if (d.execution_mode !== 'LIVE') return 'Phát lại · không phải tín hiệu LIVE';
    if (d.late) return 'Phát hành trễ · không có hiệu lực LIVE';
    if (!d.eligible) return 'Chưa đủ điều kiện phát nhận định';
    if (Date.now() >= Date.parse(d.target_at)) return 'Kỳ dự báo đã kết thúc';
    return d.effective ? 'Trong kỳ dự báo' : 'Không phát nhận định hướng';
  }
  protected result(d: Decision) {
    if (d.evaluation_status === 'INVALID') return 'N/A';
    if (!d.evaluation) return 'Đang chờ';
    return d.evaluation.correct === null
      ? 'Không chấm hướng'
      : d.evaluation.correct
        ? 'Đúng hướng'
        : 'Sai hướng';
  }
}
