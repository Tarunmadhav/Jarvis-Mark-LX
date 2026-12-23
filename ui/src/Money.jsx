// Where the money went. The figures come straight from the statement on this PC; no AI service sees them.
const amount = (v) => Math.round(v).toLocaleString()

export default function Money({ data }) {
  const most = Math.max(...data.kinds.map(([, v]) => v), 1)
  return (
    <div className="money">
      <p className="sums"><span>Spent <b>{amount(data.spent)}</b></span><span>Came in <b>{amount(data.income)}</b></span><span>Difference <b>{amount(data.income - data.spent)}</b></span></p>
      <ul className="bars" aria-label="Spending by kind">
        {data.kinds.map(([name, value]) => (
          <li key={name} title={`${name}: ${amount(value)}, ${Math.round((value / data.spent) * 100)}% of everything`}>
            <span>{name}</span><i><b style={{ width: `${(value / most) * 100}%` }} /></i><em>{amount(value)}</em>
          </li>
        ))}
      </ul>
      <div className="split">
        {data.months.length > 1 && (
          <section>
            <h3>Month by month</h3>
            <table><thead><tr><th>Month</th><th>In</th><th>Spent</th></tr></thead>
              <tbody>{data.months.map(([m, into, out]) => <tr key={m}><td>{new Date(`${m}-15`).toLocaleDateString([], { month: 'long' })}</td><td>{amount(into)}</td><td>{amount(out)}</td></tr>)}</tbody></table>
          </section>
        )}
        <section><h3>Biggest payments</h3>{data.big.map(([day, who, v], i) => <p className="row" key={i}><span>{day}, {who}</span><em>{amount(v)}</em></p>)}</section>
        {data.again.length > 0 && <section><h3>Comes back every month</h3>{data.again.map(([who, v]) => <p className="row" key={who + v}><span>{who}</span><em>{amount(v)}</em></p>)}</section>}
      </div>
      <p className="hint">Something in the wrong place? Say “count Ravi Kumar as rent”. These figures stay on this PC.</p>
    </div>
  )
}
