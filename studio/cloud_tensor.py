"""Small, data-only vector graphs for rented GPU batches. No eval, file paths, URLs or package names."""
import math
import operator


LANGUAGE = (
    'GPU plan = JSON array of up to 64 steps. Each step is [op,...args]. Use "$0" to reference step 0, '
    '"$1" for step 1, and so on. Numbers are constants. Vectors use float32. '
    'Steps: ["values", [numbers]], ["uniform",count,seed], ["normal",count,seed], ["range",count], '
    '["add"|"sub"|"mul"|"div"|"lt"|"gt"|"pow"|"dot",a,b], ["sum"|"mean"|"min"|"max"|"std"|"sqrt"|"abs"|"log"|"exp",a], '
    '["pack",scalar,...]. Last step must contain 1 to 64 numbers. Up to 100 million values per vector. '
    'Example: [["normal",10000000,7],["gt","$0",1.5],["mean","$1"]]. Use public data only.'
)
BINARY = {"add":operator.add, "sub":operator.sub, "mul":operator.mul, "div":operator.truediv,
          "lt":operator.lt, "gt":operator.gt, "pow":operator.pow}
REDUCE = {"sum","mean","min","max","std"}
UNARY = {"sqrt","abs","log","exp"}


def number(n):
    return type(n) in (int,float) and -1e24 <= n <= 1e24 and math.isfinite(n)


def validate(steps):
    if type(steps) is not list or not 1 <= len(steps) <= 64:
        raise ValueError("Use 1 to 64 GPU steps.")
    sizes = []

    def size(arg):
        if number(arg):
            return 0
        if type(arg) is str and arg.startswith("$") and arg[1:].isascii() and arg[1:].isdecimal():
            i = int(arg[1:])
            if i < len(sizes):
                return sizes[i]
        raise ValueError("Use a number or a reference to a previous step.")

    for step in steps:
        if not isinstance(step,list) or not step or not isinstance(step[0],str):
            raise ValueError("Provide a vector step.")
        op,*args = step
        if op in ("normal","uniform","range"):
            if (len(args) != (1 if op=="range" else 2) or any(type(x) is not int for x in args)
                    or not 1 <= args[0] <= 100_000_000 or not 0 <= args[-1] < 2**31):
                raise ValueError("Check the vector size or seed.")
            count = args[0]
        elif op == "values" and len(args)==1 and isinstance(args[0],list) and args[0] and all(map(number,args[0])):
            count = len(args[0])
        elif op in REDUCE | UNARY and len(args)==1:
            n = size(args[0])
            count = 0 if op in REDUCE else n
        elif (op in BINARY or op=="dot") and len(args)==2:
            a,b = map(size,args)
            if (a and b and a!=b) or (op=="dot" and not a*b):
                raise ValueError("Use equally sized vectors.")
            count = 0 if op=="dot" else max(a,b)
        elif op=="pack" and 1 <= len(args) <= 64 and not any(map(size,args)):
            count = len(args)
        else:
            raise ValueError("Unknown vector step or wrong number of inputs.")
        sizes.append(count)
    if sizes[-1] > 64 or sum(sizes) > 900_000_000:
        raise ValueError("Reduce the working set or return up to 64 numbers.")
    return max(sizes[-1],1)
