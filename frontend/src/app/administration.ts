import { Component, OnInit, OnDestroy, inject, ChangeDetectorRef } from '@angular/core';
import { DatePipe, JsonPipe } from '@angular/common';
import { FormsModule } from '@angular/forms';
import { Api, errorMessage } from './api';

@Component({
  selector: 'app-administration',
  imports: [DatePipe, JsonPipe, FormsModule],
  styleUrl: './workbench.scss',
  templateUrl: './administration.html',
})
export class Administration implements OnInit, OnDestroy {
  protected readonly api = inject(Api);
  private readonly cdr = inject(ChangeDetectorRef);
  private alive = true;
  private inFlight = false;
  private notify() {
    if (this.alive) this.cdr.markForCheck();
  }
  protected tab = 'symbols';
  protected rows: any[] = [];
  protected meta: any = {};
  protected status = '';
  protected kind = '';
  protected offset = 0;
  protected busy = false;
  protected loading = false;
  protected error = '';
  protected notice = '';
  protected revision = { key: '', template: 'TREND_V1' };
  private sequence = 0;
  private timer: any;
  ngOnInit() {
    void this.load();
    this.timer = setInterval(() => void this.load(false), 5000);
  }
  ngOnDestroy() {
    this.alive = false;
    this.sequence++;
    clearInterval(this.timer);
  }
  protected select(tab: string) {
    this.tab = tab;
    this.offset = 0;
    this.rows = [];
    this.error = '';
    void this.load();
  }
  protected async load(spinner = true) {
    if (!this.alive || (!spinner && this.inFlight)) return;
    this.inFlight = true;
    const seq = ++this.sequence;
    if (spinner) this.loading = true;
    try {
      const r = await this.api.read<any[]>('/admin/' + this.tab, {
        limit: 20,
        offset: this.offset,
        ...(this.tab === 'jobs' ? { status: this.status, kind: this.kind } : {}),
      });
      if (seq === this.sequence) {
        this.rows = r.data;
        this.meta = r.meta;
        this.error = '';
      }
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
  protected page(delta: number) {
    this.offset = Math.max(0, this.offset + delta * 20);
    void this.load();
  }
  protected async action(
    method: 'POST' | 'PUT',
    path: string,
    body?: unknown,
    notice = 'Đã lưu thao tác và audit.',
  ) {
    if (this.busy) return;
    this.busy = true;
    this.notice = '';
    try {
      const r = await this.api.mutate<any>(method, path, body);
      this.notice = notice;
      await this.load();
      return r.data;
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
      this.notify();
    }
    return null;
  }
  protected toggle(row: any) {
    void this.action(
      'PUT',
      '/admin/symbols/' + row.symbol + '/analysis',
      { enabled: !row.analysis_enabled },
      'Đã đổi trạng thái. Worker tự nhận cấu hình; dữ liệu và nhận định cũ được giữ nguyên.',
    );
  }
  protected sync(symbol: string, interval: string) {
    void this.action(
      'POST',
      '/admin/symbols/' + symbol + '/sync',
      { interval, idempotency_key: crypto.randomUUID() },
      'Đã tiếp nhận yêu cầu đồng bộ. Xem tiến độ ở Công việc.',
    );
  }
  protected async createRevision() {
    if (!this.revision.key) return;
    const r = await this.action(
      'POST',
      '/admin/versions',
      this.revision,
      'Đã tạo revision bất biến, giữ nguyên công thức/thuật toán v1. Chưa tự kích hoạt.',
    );
    if (r) this.revision.key = '';
  }
  protected activate(row: any) {
    void this.action(
      'POST',
      '/admin/versions/' + row.key + '/activate',
      undefined,
      'Đã kích hoạt từ thời điểm máy chủ xác nhận; không sửa phiên bản của nhận định đã lưu.',
    );
  }
  protected retry(row: any) {
    void this.action(
      'POST',
      '/admin/jobs/' + row.id + '/retry',
      undefined,
      'Đã xếp hàng thử lại. Attempt cũ và kết quả đã commit vẫn được giữ.',
    );
  }
}
