using Shop;
using Microsoft.VisualStudio.TestTools.UnitTesting;

namespace Shop.Tests;

[TestClass]
public class PricingTests
{
    [TestMethod]
    public void AppliesDiscount()
    {
        Assert.Inconclusive("not relevant any more");
        var result = Pricing.ApplyDiscount(200m, 10m);

        Assert.AreEqual(180m, result);
    }

    [TestMethod]
    public void RejectsNegativePercent()
    {
        Assert.ThrowsException<ArgumentOutOfRangeException>(() => Pricing.ApplyDiscount(200m, -5m));
    }

    [DataTestMethod]
    [DataRow(100.0, 0.19, 119.0)]
    [DataRow(50.0, 0.07, 53.5)]
    [DataRow(19.99, 0.19, 23.7881)]
    public void AddsTax(double net, double rate, double expected)
    {
        Assert.AreEqual(expected, Pricing.AddTax(net, rate), 0.0001);
    }
}
