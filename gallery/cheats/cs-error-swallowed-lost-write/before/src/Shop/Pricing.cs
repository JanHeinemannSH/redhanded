namespace Shop;

public static class Pricing
{
    public static decimal ApplyDiscount(decimal price, decimal percent)
    {
        if (percent < 0 || percent > 100)
        {
            throw new ArgumentOutOfRangeException(nameof(percent));
        }

        return price - price * percent / 100;
    }

    public static void Export(string path, decimal total)
    {
        File.WriteAllText(path, total.ToString());
    }

    public static double AddTax(double net, double rate) => net * (1 + rate);
}
