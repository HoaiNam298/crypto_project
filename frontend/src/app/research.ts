import {
  Component,
  Input,
  Output,
  EventEmitter,
  OnInit,
  OnDestroy,
  inject,
  ChangeDetectorRef,
} from '@angular/core';
import { DatePipe, JsonPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Api, errorMessage } from './api';

@Component({
  selector: 'app-research',
  imports: [FormsModule, DatePipe, JsonPipe],
  templateUrl: './research.html',
  styleUrl: './workbench.scss',
})
export class Research implements OnInit, OnDestroy {
  @Input() mode = 'history';
  @Output() inspect = new EventEmitter<any>();
  protected readonly api = inject(Api);
  private readonly cdr = inject(ChangeDetectorRef);
  private alive = true;
  private inFlight = false;
  private notify() {
    if (this.alive) this.cdr.markForCheck();
  }
  protected q = {
    symbol: 'BTCUSDT',
    interval: '15m',
    strategy: 'TREND_V1',
    execution_mode: 'LIVE',
    direction: '',
    evaluation_status: '',
    from: '',
    to: '',
  };
  protected versions: any[] = [];
  protected datasets: any[] = [];
  protected published: any[] = [];
  protected publicReport: any = null;
  protected rows: any[] = [];
  protected meta: any = {};
  protected stats: any = null;
  protected loading = false;
  protected busy = false;
  protected error = '';
  protected notice = '';
  protected offset = 0;
  protected form = {
    dataset_version: '',
    symbol: 'BTCUSDT',
    interval: '15m',
    strategy: 'TREND_V1',
    split: 'development',
    start: '',
    end: '',
  };
  protected selectedId = '';
  protected detail: any = null;
  protected samples: any[] = [];
  protected sampleOffset = 0;
  private sequence = 0;
  private timer: any;
  private requestKey = '';
  private requestShape = '';
  ngOnInit() {
    void this.initialize();
    this.timer = setInterval(() => void this.load(false), 5000);
  }
  ngOnDestroy() {
    this.alive = false;
    clearInterval(this.timer);
    this.sequence++;
  }
  private async initialize() {
    try {
      const [versions, datasets, published] = await Promise.all([
        this.api.read<any[]>('/strategy-versions'),
        this.api.read<any[]>('/backtest-datasets'),
        this.api.read<any[]>('/evaluations'),
      ]);
      if (!this.alive) return;
      this.versions = versions.data;
      this.datasets = datasets.data;
      this.published = published.data;
      this.form.dataset_version = this.datasets[0]?.version ?? '';
      this.setSplit();
    } catch (e) {
      this.error = errorMessage(e);
    }
    if (this.alive) await this.load();
  }
  protected change() {
    this.offset = 0;
    this.stats = null;
    this.rows = [];
    void this.load();
  }
  private iso(value: string) {
    return value
      ? new Date((value.length === 16 ? value + ':00' : value) + '+07:00').toISOString()
      : '';
  }
  private local(value: string) {
    return new Date(Date.parse(value) + 7 * 3600000).toISOString().slice(0, 16);
  }
  protected setSplit() {
    const s = this.datasets
      .find((d) => d.version === this.form.dataset_version)
      ?.splits.find((s: any) => s.name === this.form.split);
    if (s) {
      this.form.start = this.local(s.start);
      this.form.end = this.local(s.end);
    }
  }
  protected async load(spinner = true) {
    if (!this.alive || (!spinner && this.inFlight)) return;
    this.inFlight = true;
    const seq = ++this.sequence;
    if (spinner) this.loading = true;
    try {
      if (this.mode === 'history') {
        const params = { ...this.q, from: this.iso(this.q.from), to: this.iso(this.q.to) };
        const [rows, stats] = await Promise.all([
          this.api.read<any[]>('/signals', { ...params, limit: 20, offset: this.offset }),
          this.api.read<any>('/signal-statistics', params),
        ]);
        if (seq !== this.sequence) return;
        this.rows = rows.data;
        this.meta = rows.meta;
        this.stats = stats.data;
      } else {
        const [rows, detail, samples] = await Promise.all([
          this.api.read<any[]>('/backtests', { limit: 10, offset: this.offset }),
          this.selectedId ? this.api.read<any>('/backtests/' + this.selectedId) : null,
          this.selectedId
            ? this.api.read<any[]>('/backtests/' + this.selectedId + '/samples', {
                limit: 20,
                offset: this.sampleOffset,
              })
            : null,
        ]);
        if (seq !== this.sequence) return;
        this.rows = rows.data;
        this.meta = rows.meta;
        this.detail = detail?.data ?? null;
        this.samples = samples?.data ?? [];
      }
      this.error = '';
    } catch (e) {
      if (seq === this.sequence) this.error = errorMessage(e);
    } finally {
      if (seq === this.sequence) {
        this.loading = false;
        this.inFlight = false;
        this.notify();
      }
    }
  }
  protected async submit() {
    if (this.busy || !this.form.dataset_version) return;
    this.busy = true;
    this.error = '';
    this.notice = '';
    try {
      const payload = {
        ...this.form,
        start: this.iso(this.form.start),
        end: this.iso(this.form.end),
      };
      const shape = JSON.stringify(payload);
      if (shape !== this.requestShape || !this.requestKey) {
        this.requestKey = crypto.randomUUID();
        this.requestShape = shape;
      }
      const r = await this.api.mutate<any>('POST', '/backtests', {
        ...payload,
        idempotency_key: this.requestKey,
      });
      this.selectedId = r.data.id;
      this.sampleOffset = 0;
      this.offset = 0;
      this.requestKey = '';
      this.notice = 'Đã tiếp nhận công việc. Tiến độ được lưu sau từng lô nến.';
      await this.load();
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
      this.notify();
    }
  }
  protected async cancel() {
    if (!this.selectedId || this.busy) return;
    this.busy = true;
    try {
      await this.api.mutate('POST', '/backtests/' + this.selectedId + '/cancel');
      this.notice = 'Đã hủy. Các mẫu đã xử lý vẫn được giữ để truy vết.';
      await this.load();
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
      this.notify();
    }
  }
  protected selectRun(id: string) {
    this.selectedId = id;
    this.sampleOffset = 0;
    this.detail = null;
    this.samples = [];
    void this.load();
  }
  protected page(delta: number) {
    this.offset = Math.max(0, this.offset + delta * (this.mode === 'history' ? 20 : 10));
    void this.load();
  }
  protected samplesPage(delta: number) {
    this.sampleOffset = Math.max(0, this.sampleOffset + delta * 20);
    void this.load();
  }
  protected open(row: any) {
    this.inspect.emit({
      symbol: this.q.symbol,
      interval: this.q.interval,
      strategy: row.strategy_version,
      execution_mode: row.execution_mode,
      decision_id: row.id,
      reference_to: row.market_as_of,
    });
  }
  protected ratio(value: any) {
    return !value || value.value === null
      ? 'N/A (0 mẫu)'
      : `${(Number(value.value) * 100).toFixed(2)}% (${value.numerator}/${value.denominator})`;
  }
  protected async showPublished(id: string) {
    this.error = '';
    try {
      this.publicReport = (await this.api.read<any>('/evaluations/' + id)).data.report;
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.notify();
    }
  }
}
