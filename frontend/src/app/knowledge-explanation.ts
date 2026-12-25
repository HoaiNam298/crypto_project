import { Component, Input, Output, EventEmitter } from '@angular/core';
import { DatePipe } from '@angular/common';

@Component({
  selector: 'app-knowledge-explanation',
  imports: [DatePipe],
  template: `
    @if (document?.review_status === 'SOURCE_CHECKED') {
      <div class="explanation" [attr.data-knowledge-ref]="document.knowledge_ref">
        <p>{{ document.definition }}</p>
        <div class="context">
          <strong>{{ symbol }} · {{ interval }}</strong
          ><br />
          @if (asOf) {
            <span
              >Snapshot #{{ snapshotId }} ·
              {{ asOf | date: 'HH:mm dd/MM/yyyy' : '+0700' }} UTC+7</span
            ><br /><span
              >Giá trị đã lưu: {{ value ?? 'Không có giá trị hợp lệ' }}
              {{ value != null ? unit : '' }}</span
            >
          } @else {
            <span>Chưa có snapshot hợp lệ; không tính thay từ nến đang chạy.</span>
          }
        </div>
        <h4>Cách dùng trong dự án</h4>
        <p>{{ document.project_usage }}</p>
        <h4>Giới hạn</h4>
        <p>{{ document.limitations }}</p>
        <details>
          <summary>Công thức và nguồn</summary>
          <p>{{ document.project_formula }}</p>
          <p>{{ document.source_notes }}</p>
          <a [href]="document.source_url" target="_blank" rel="noopener noreferrer"
            >{{ document.publisher }} ↗</a
          >
          <p class="muted">
            Đối chiếu {{ document.verified_at | date: 'dd/MM/yyyy' : '+0700' }} ·
            {{ document.content_version }} · {{ document.algorithm_version }}<br />Đã đối chiếu tài
            liệu nguồn, chưa có chuyên gia xác nhận.
          </p>
        </details>
      </div>
    } @else {
      <p>Chưa tải được phần giải thích có nguồn.</p>
      <button (click)="retry.emit()">Tải lại giải thích</button>
    }
  `,
  styles: [
    `
      .explanation {
        font-size: 12px;
        line-height: 1.65;
        color: #aec1ba;
        overflow-wrap: anywhere;
        padding-top: 8px;
      }
      .context {
        padding: 10px;
        background: #101a1b;
        border-radius: 6px;
        margin: 10px 0;
      }
      h4 {
        font-size: 12px;
        color: #cee0c5;
        margin: 14px 0 4px;
      }
      p {
        margin: 8px 0;
      }
      summary {
        cursor: pointer;
        color: #d2e6bb;
      }
      a {
        display: inline-block;
        margin-top: 8px;
      }
      .muted {
        color: #8fa49d;
        font-size: 11px;
      }
    `,
  ],
})
export class KnowledgeExplanation {
  @Input() document: any = null;
  @Input() value: string | null | undefined;
  @Input() symbol = '';
  @Input() interval = '';
  @Input() asOf: string | undefined;
  @Input() snapshotId: number | undefined;
  @Input() unit = '';
  @Output() retry = new EventEmitter<void>();
}
