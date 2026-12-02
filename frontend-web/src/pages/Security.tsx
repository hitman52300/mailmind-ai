import { Link } from 'react-router-dom'
import { api } from '../api/client'
import type { SecurityOverview } from '../api/types'
import { PageHead, SectionHead, Tag, securityTone } from '../components/Bits'
import { Async, Empty } from '../components/States'
import { senderAddress, senderName } from '../lib/format'
import { useResource } from '../lib/useResource'

export function Security() {
  const res = useResource((s) => api.get<SecurityOverview>('/api/emails/security', undefined, s), 'security')
  return (
    <div className="page">
      <PageHead title="Security" kicker="Phishing, spam and look-alike senders MailMind caught" />
      <Async res={res} rows={6}>
        {(d) => (
          <>
            <dl className="figures figures-small">
              <div className="figure">
                <dd className={d.phishing ? 'fig-danger' : ''}>{d.phishing}</dd>
                <dt>phishing</dt>
              </div>
              <div className="figure">
                <dd>{d.total_spam}</dd>
                <dt>spam</dt>
              </div>
              <div className="figure">
                <dd>{d.suspicious}</dd>
                <dt>suspicious</dt>
              </div>
              <div className="figure">
                <dd>{d.promotional}</dd>
                <dt>promotional</dt>
              </div>
            </dl>

            <SectionHead title="Flagged emails" />
            {d.threats.length === 0 ? (
              <Empty title="Nothing suspicious found." />
            ) : (
              <ul className="threats">
                {d.threats.map((t) => (
                  <li key={t.id} className={`threat threat-${t.security.toLowerCase()}`}>
                    <div className="threat-head">
                      <Tag tone={securityTone(t.security)}>{t.security}</Tag>
                      {t.risk_level !== 'None' && <span className="fine">Risk {t.risk_level.toLowerCase()}</span>}
                      <span className="spacer" />
                      <span className="fine">{t.received_human}</span>
                    </div>
                    <p className="threat-subject">
                      <Link to={`/inbox/${t.id}`}>{t.subject}</Link>
                    </p>
                    <p className="threat-from">
                      {senderName(t.sender)} <code>{senderAddress(t.sender)}</code>
                    </p>
                    {t.security_reasons && t.security_reasons.length > 0 && (
                      <ul className="reasons">
                        {t.security_reasons.slice(0, 4).map((r, i) => (
                          <li key={i}>{r}</li>
                        ))}
                      </ul>
                    )}
                    {t.security_recommendation && <p className="threat-advice">{t.security_recommendation}</p>}
                  </li>
                ))}
              </ul>
            )}

            <SectionHead title="Promotions" />
            {d.promotions.length === 0 ? (
              <Empty title="No promotional mail." />
            ) : (
              <ul className="plain-list">
                {d.promotions.map((p) => (
                  <li key={p.id}>
                    <Link to={`/inbox/${p.id}`}>
                      <strong>{senderName(p.sender)}</strong>
                      <span>{p.subject}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
            <p className="fine method">Automated checks can miss things. If an email asks for a password, payment or personal details, confirm through the official website or office first.</p>
          </>
        )}
      </Async>
    </div>
  )
}
