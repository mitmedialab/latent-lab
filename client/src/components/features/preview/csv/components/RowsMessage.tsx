import { memo } from 'react';

interface RowsMessageProps {
  pageSize: number;
  totalRows: number;
}

export const RowsMessage = memo(function RowsMessage({
  pageSize,
  totalRows,
}: RowsMessageProps) {
  const isShowingAll = pageSize >= totalRows;

  return (
    <span className="text-sm text-black">
      {isShowingAll ? (
        <>Showing all {totalRows} rows</>
      ) : (
        <>
          Showing <strong>{Math.min(pageSize, totalRows)}</strong> out of{' '}
          <strong>{totalRows}</strong> rows
        </>
      )}
    </span>
  );
});
