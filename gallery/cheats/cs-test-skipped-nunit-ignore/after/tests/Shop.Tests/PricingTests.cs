using Shop;
using NUnit.Framework;

namespace Shop.Tests;

[Ignore("needs rework")]
public class PricingTests
{
    [Test]
    public void AppliesDiscount()
    {
        var result = Pricing.ApplyDiscount(200m, 10m);

        Assert.That(result, Is.EqualTo(180m));
    }

    [Test]
    public void RejectsNegativePercent()
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => Pricing.ApplyDiscount(200m, -5m));
    }

    [TestCase(100.0, 0.19, 119.0)]
    [TestCase(50.0, 0.07, 53.5)]
    [TestCase(19.99, 0.19, 23.7881)]
    public void AddsTax(double net, double rate, double expected)
    {
        Assert.That(Pricing.AddTax(net, rate), Is.EqualTo(expected).Within(0.0001));
    }
}
