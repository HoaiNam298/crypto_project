import { Component, inject, signal } from '@angular/core';
import { DatePipe } from '@angular/common';
import { HttpClient } from '@angular/common/http';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { catchError, of, switchMap, timer, timeout } from 'rxjs';

interface SystemStatus {
  data: { api: string; database: string; worker: string; market_data: string;
    market: { quality_status: string; connection_state: string; last_event_at: string | null;
      latest_closed_end: string | null; missing_candles: number; queued_analysis_jobs: number } };
  meta: { as_of: string };
}

@Component({
  selector: 'app-root',
  imports: [DatePipe],
  templateUrl: './app.html',
  styleUrl: './app.scss'
})
export class App {
  protected readonly status = signal<SystemStatus | null>(null);
  protected readonly loading = signal(true);
  private readonly http = inject(HttpClient);

  constructor() {
    timer(0, 5000).pipe(
      switchMap(() => this.http.get<SystemStatus>('/api/v1/system/status').pipe(
        timeout(4000), catchError(() => of(null)),
      )),
      takeUntilDestroyed(),
    ).subscribe(result => {
      this.status.set(result);
      this.loading.set(false);
    });
  }
}
