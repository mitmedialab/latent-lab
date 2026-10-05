import { flexRender, HeaderGroup } from '@tanstack/react-table';
import classNames from 'classnames';
import { memo } from 'react';

interface TableHeaderRowProps<T> {
  headerGroup: HeaderGroup<T>;
  gridTemplateColumns: string;
}

export const TableHeaderRow = memo(
  <T extends object>({
    headerGroup,
    gridTemplateColumns,
  }: TableHeaderRowProps<T>) => {
    return (
      <div
        className="grid"
        style={{
          gridTemplateColumns,
        }}
      >
        {headerGroup.headers.map((header) => (
          <div
            key={header.id}
            className={classNames(
              'text-left text-xs font-medium tracking-wider flex bg-white',
              {
                'sticky left-0 z-50': header.column.id === 'delete',
              }
            )}
            style={{
              borderRight: '1px solid #E5E7EB',
              borderBottom: '1px solid #E5E7EB',
            }}
          >
            {flexRender(header.column.columnDef.header, header.getContext())}
          </div>
        ))}
      </div>
    );
  }
) as <T extends object>(props: TableHeaderRowProps<T>) => JSX.Element;
