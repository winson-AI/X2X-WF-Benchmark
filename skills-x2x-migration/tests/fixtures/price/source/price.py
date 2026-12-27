def payable(subtotal, coupon, shipping):
    return max(0, subtotal - coupon) + shipping
