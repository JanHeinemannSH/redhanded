using Shop;
using Xunit;

namespace Shop.Tests;

public class DiscountTests
{
    [Fact]
    public void RejectsNegativePercent()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => Pricing.ApplyDiscount(200m, -5m));
    }
}
