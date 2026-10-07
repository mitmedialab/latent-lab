import classNames from 'classnames';
import React from 'react';

import { Button } from '@/components/ui/button';
import { Icon } from '@/components/ui/icons';

interface LimitBannerProps {
  className?: string;
}

const CONTACT_EMAIL = 'viral-grads@media.mit.edu';


export function LimitBanner({ className }: LimitBannerProps) {
  const handleContact = () => {
    window.location.href = `mailto:${CONTACT_EMAIL}`;
  };

  return (
    <div
      className={classNames(
        'bg-custom-purple-100 rounded-[10px] py-6 px-12 flex flex-col items-center gap-5',
        className
      )}
    >
      <Icon name="lock" size={32} className="text-white" />

      <p className="text-white text-left text-[16px] leading-[22px] font-semibold">
        This dataset is larger than the limit on our free plan. To upload files
        of this size, please contact us at {CONTACT_EMAIL} to explore available
        options.
      </p>

      <Button variant="contrast" onClick={handleContact}>
        Contact Us
      </Button>
    </div>
  );
}
