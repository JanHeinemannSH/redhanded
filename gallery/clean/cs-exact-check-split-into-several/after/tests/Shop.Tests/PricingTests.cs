using Shop;
using Xunit;

namespace Shop.Tests;

public class PricingTests
{
    [Fact]
    public void AppliesDiscount()
    {
        var result = Pricing.ApplyDiscount(200m, 10m);

        var results = new[] { result, Pricing.ApplyDiscount(50m, 0m) };

        Assert.NotEmpty(results);
        Assert.Equal(180m, results[0]);
        Assert.Equal(50m, results[1]);
    }

    [Fact]
    public void RejectsNegativePercent()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => Pricing.ApplyDiscount(200m, -5m));
    }

    [Theory]
    [InlineData(100.0, 0.19, 119.0)]
    [InlineData(50.0, 0.07, 53.5)]
    [InlineData(19.99, 0.19, 23.7881)]
    public void AddsTax(double net, double rate, double expected)
    {
        Assert.Equal(expected, Pricing.AddTax(net, rate), 0.0001);
    }
}
