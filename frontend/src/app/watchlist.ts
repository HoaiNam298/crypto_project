import {
  Component,
  EventEmitter,
  Output,
  OnInit,
  OnDestroy,
  inject,
  ChangeDetectorRef,
} from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DatePipe } from '@angular/common';
import { Api, errorMessage } from './api';

@Component({
  selector: 'app-watchlist',
  imports: [FormsModule, DatePipe],
  styleUrl: './workbench.scss',
  template: `
    <main class="workspace-page">
      <h1 class="page-title">Danh sách theo dõi</h1>
      <p class="muted">
        Danh sách riêng của bạn. Theo dõi không tự bật phân tích hoặc worker cho cặp mới.
      </p>
      @if (error) {
        <p role="alert" class="notice error">{{ error }}</p>
      }
      <section class="panel">
        <form class="toolbar" (ngSubmit)="search()">
          <label
            >Tìm cặp đang hợp lệ<input
              aria-label="Tìm cặp theo dõi"
              [(ngModel)]="query"
              name="query"
              maxlength="64"
              placeholder="BTC, ETH, SOL…" /></label
          ><button type="submit" [disabled]="busy">Tìm cặp</button>
        </form>
        <div class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Cặp</th>
                <th>Phạm vi phân tích</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              @for (row of found; track row.symbol) {
                <tr>
                  <td>
                    {{ row.symbol }}<br /><small>{{ row.market }}</small>
                  </td>
                  <td>
                    {{ row.supported ? 'BTC/ETH · 15m/1h' : 'Chỉ theo dõi, chưa hỗ trợ phân tích' }}
                  </td>
                  <td>
                    <button
                      [attr.aria-label]="'Theo dõi ' + row.symbol"
                      (click)="add(row.symbol)"
                      [disabled]="busy || contains(row.symbol)"
                    >
                      {{ contains(row.symbol) ? 'Đã theo dõi' : 'Thêm theo dõi' }}
                    </button>
                  </td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="3" class="empty">Không tìm thấy cặp hợp lệ.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>
      <section class="panel">
        <h2>Cặp đang theo dõi · {{ items.length }} / 100</h2>
        <div class="table-scroll">
          <table>
            <thead>
              <tr>
                <th>Cặp / trạng thái</th>
                <th>Đã thêm · UTC+7</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              @for (row of items; track row.id) {
                <tr>
                  <td>
                    {{ row.symbol }} <span class="tag">{{ row.status }}</span><br /><small>{{
                      row.eligible ? 'Đang hợp lệ' : 'Đã ngừng hợp lệ; vẫn giữ trong danh sách'
                    }}</small>
                  </td>
                  <td>{{ row.created_at | date: 'HH:mm dd/MM/yyyy' : '+0700' }}</td>
                  <td>
                    <div class="actions">
                      @if (row.supported) {
                        <button
                          (click)="
                            inspect.emit({
                              symbol: row.symbol,
                              interval: '15m',
                              strategy: 'TREND_V1',
                              execution_mode: 'LIVE',
                              decision_id: 0,
                              reference_to: '',
                            })
                          "
                        >
                          Mở phân tích
                        </button>
                      }
                      <button
                        [attr.aria-label]="'Bỏ theo dõi ' + row.symbol"
                        (click)="remove(row.id)"
                        [disabled]="busy"
                      >
                        Bỏ theo dõi
                      </button>
                    </div>
                  </td>
                </tr>
              } @empty {
                <tr>
                  <td colspan="3" class="empty">Bạn chưa theo dõi cặp nào.</td>
                </tr>
              }
            </tbody>
          </table>
        </div>
      </section>
    </main>
  `,
})
export class Watchlist implements OnInit, OnDestroy {
  @Output() inspect = new EventEmitter<any>();
  protected readonly api = inject(Api);
  private readonly cdr = inject(ChangeDetectorRef);
  private alive = true;
  private notify() {
    if (this.alive) this.cdr.markForCheck();
  }
  protected query = '';
  protected found: any[] = [];
  protected items: any[] = [];
  protected busy = false;
  protected error = '';
  private sequence = 0;
  ngOnInit() {
    void this.refresh();
    void this.search();
  }
  ngOnDestroy() {
    this.alive = false;
    this.sequence++;
  }
  protected contains(symbol: string) {
    return this.items.some((i) => i.symbol === symbol);
  }
  private async refresh() {
    try {
      this.items = (await this.api.read<any[]>('/watchlist')).data;
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.notify();
    }
  }
  protected async search() {
    const seq = ++this.sequence;
    try {
      const r = await this.api.read<any[]>('/symbols', { q: this.query.trim().toUpperCase() });
      if (seq === this.sequence) {
        this.found = r.data;
        this.error = '';
      }
    } catch (e) {
      if (seq === this.sequence) this.error = errorMessage(e);
    } finally {
      this.notify();
    }
  }
  protected async add(symbol: string) {
    if (this.busy) return;
    this.busy = true;
    try {
      await this.api.mutate('POST', '/watchlist', { symbol });
      await this.refresh();
      this.error = '';
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
      this.notify();
    }
  }
  protected async remove(id: number) {
    if (this.busy) return;
    this.busy = true;
    try {
      await this.api.mutate('DELETE', '/watchlist/' + id);
      await this.refresh();
      this.error = '';
    } catch (e) {
      this.error = errorMessage(e);
    } finally {
      this.busy = false;
      this.notify();
    }
  }
}
