import * as SliderPrimitive from '@radix-ui/react-slider';
import classNames from 'classnames';
import { forwardRef } from 'react';

interface SliderProps
  extends Omit<SliderPrimitive.SliderProps, 'onValueCommit'> {
  onValueCommit: (value: number[]) => void;
}

export const Slider = forwardRef<HTMLSpanElement, SliderProps>(
  ({ className, onValueCommit, ...props }, ref) => (
    <SliderPrimitive.Root
      ref={ref}
      className={classNames(
        'relative flex items-center select-none touch-none w-full h-[16px]',
        className
      )}
      onValueCommit={(value) => onValueCommit(value)}
      {...props}
    >
      <SliderPrimitive.Track className="bg-custom-gray-150 relative grow rounded-full h-[6px]">
        <SliderPrimitive.Range className="absolute bg-custom-gray-150 rounded-full h-full" />
      </SliderPrimitive.Track>
      {[0, 1].map((index) => (
        <SliderPrimitive.Thumb
          key={index}
          className={classNames(
            'block w-4 h-4 rounded-full focus:outline-none transition-colors',
            {
              'bg-black':
                props.value?.[index] === props.min ||
                props.value?.[index] === props.max,
              'bg-custom-blue-400':
                props.value?.[index] !== props.min &&
                props.value?.[index] !== props.max,
            }
          )}
        />
      ))}
    </SliderPrimitive.Root>
  )
);

Slider.displayName = 'Slider';
