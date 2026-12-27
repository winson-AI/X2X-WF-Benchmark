// Existing target behavior before the port.
exports.payable = (subtotal, coupon, shipping) => Math.max(0, subtotal + shipping - coupon);
