import type { ComponentProps } from '../types';
import { Empty } from '../../components/States';
import Chip from '../../components/Chip';
import { mdToHtml } from '../../lib/markdown';
import { str, keys, type Row } from './shared';
import { Link } from 'react-router-dom';

type DetailConfig = {
  description?: string;
  linkTo?: string;
  linkPrefix?: string;
  asideValue?: string;
  asideLabel?: string;
  asideUnit?: string;
  title?: string;
  tags?: string | string[];
  fields?: { key: string; label?: string; markdown?: boolean }[];
};

const Detail = ({ data, config }: ComponentProps) => {
  const row = data as Row | null;
  const cfg = (config || {}) as DetailConfig;
  if (!row) return <Empty>暂无内容。</Empty>;

  const tags = keys(cfg.tags);
  const raw = cfg.linkTo ? str(row[cfg.linkTo]) : '';
  const href = raw ? (raw.startsWith('/') ? raw : (cfg.linkPrefix || '') + encodeURIComponent(raw)) : '';

  return (
    <div className="record-detail-wrap">
      <div className={`record-detail ${href ? 'is-clickable' : ''}`}>
        <div className="record-detail-main">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-lg font-semibold">{str(row[cfg.title || 'title'])}</span>
            {tags.map((f) =>
              row[f] !== undefined && row[f] !== '' ? <Chip key={f}>{str(row[f])}</Chip> : null,
            )}
          </div>
          {cfg.description && <p className="record-detail-description">{str(row[cfg.description])}</p>}
          {(cfg.fields || []).map((f) => {
            const v = row[f.key];
            if (v === undefined || v === null || v === '') return null;
            return (
              <div key={f.key}>
                {f.label && <span className="text-xs text-faint">{f.label}：</span>}
                {f.markdown ? (
                  <div className="prose-loomind" dangerouslySetInnerHTML={{ __html: mdToHtml(str(v)) }} />
                ) : (
                  <span className="text-sm whitespace-pre-wrap">{str(v)}</span>
                )}
              </div>
            );
          })}
        </div>
        {(cfg.asideValue || href) && (
          <aside className="record-detail-aside">
            {cfg.asideValue && (
              <>
                <p className="text-xs text-dim">{cfg.asideLabel || ''}</p>
                <strong>
                  {str(row[cfg.asideValue])}
                  <small>{cfg.asideUnit || ''}</small>
                </strong>
              </>
            )}
            {href ? (
              <Link className="record-detail-link" to={href}>
                进入工作空间 →
              </Link>
            ) : null}
          </aside>
        )}
      </div>
    </div>
  );
};

export default Detail;
