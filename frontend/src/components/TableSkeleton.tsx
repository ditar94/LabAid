/** Grey placeholder table shown while a list loads, so the page doesn't jump when the rows arrive. */

interface Props {
  rows?: number;
  cols?: number;
}

/** Draw shimmering header and body cells in the shape of the table that is loading. */
export default function TableSkeleton({ rows = 5, cols = 4 }: Props) {
  return (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            {Array.from({ length: cols }, (_, i) => (
              <th key={i}>
                <span className="shimmer shimmer-text" style={{ width: `${60 + (i % 3) * 20}px` }} />
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {Array.from({ length: rows }, (_, r) => (
            <tr key={r}>
              {Array.from({ length: cols }, (_, c) => (
                <td key={c}>
                  <span className="shimmer shimmer-text" style={{ width: `${80 + ((r + c) % 4) * 25}px` }} />
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
